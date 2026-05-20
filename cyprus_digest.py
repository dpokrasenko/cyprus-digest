import os
import smtplib
from datetime import datetime
from email.message import EmailMessage

import anthropic
import certifi
import feedparser
import requests
from dotenv import load_dotenv
from notion_client import Client
from notion_client.errors import APIResponseError

load_dotenv()

USER_AGENT = "Mozilla/5.0 (compatible; CyprusDigest/1.0; +https://example.local)"
RSS_FEEDS = [
    "https://cyprus-mail.com/feed",
    "https://famagusta-gazette.com/feed",
    "https://www.cyprustodayonline.com/rss/category/latest-issue-click-here",
]

MAX_ARTICLES = 5


def fetch_feed(url):
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=20,
        verify=certifi.where(),
    )
    response.raise_for_status()
    return feedparser.parse(response.content)


def fetch_articles(feeds):
    articles = []
    for url in feeds:
        try:
            feed = fetch_feed(url)
        except requests.RequestException as exc:
            print(f"  [!] Не удалось загрузить {url}: {exc}")
            continue
        for entry in feed.entries[:MAX_ARTICLES]:
            articles.append({
                "title": entry.get("title", ""),
                "summary": entry.get("summary", "")[:500],
                "source": feed.feed.get("title", url),
            })
    return articles


def make_digest(articles, api_key):
    text = ""
    for a in articles:
        text += f"Источник: {a['source']}\n"
        text += f"Заголовок: {a['title']}\n"
        text += f"Текст: {a['summary']}\n\n"

    client = anthropic.Anthropic(api_key=api_key)
    message = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=1000,
        messages=[{
            "role": "user",
            "content": f"""Ты — редактор новостного дайджеста.
Вот свежие новости Кипра за сегодня:

{text}

Сделай краткий дайджест на русском языке:
- 3-5 главных тем одним абзацем каждая
- В конце: одна строка "Главное за день"
Пиши коротко и по делу.""",
        }],
    )
    return message.content[0].text


def send_digest_email(digest, date_str):
    gmail_user = os.environ.get("GMAIL_USER")
    gmail_password = os.environ.get("GMAIL_APP_PASSWORD")
    to_email = os.environ.get("DIGEST_TO_EMAIL")

    missing = [
        name for name, value in [
            ("GMAIL_USER", gmail_user),
            ("GMAIL_APP_PASSWORD", gmail_password),
            ("DIGEST_TO_EMAIL", to_email),
        ]
        if not value
    ]
    if missing:
        raise SystemExit(
            f"Задайте в .env: {', '.join(missing)} (см. .env.example)"
        )

    subject = f"Дайджест новостей Кипра — {date_str}"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg.set_content(digest)

    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls()
        server.login(gmail_user, gmail_password)
        server.send_message(msg)


def _notion_text(value, max_len=2000):
    return value[:max_len] if value else ""


def save_articles_to_notion(articles, date_iso):
    token = os.environ.get("NOTION_TOKEN")
    database_id = os.environ.get("NOTION_DATABASE_ID")

    missing = [
        name for name, value in [
            ("NOTION_TOKEN", token),
            ("NOTION_DATABASE_ID", database_id),
        ]
        if not value
    ]
    if missing:
        raise SystemExit(
            f"Задайте в .env: {', '.join(missing)} (см. .env.example)"
        )

    notion = Client(auth=token)
    created = 0
    for article in articles:
        title = _notion_text(article.get("title", "").strip() or "Без заголовка")
        try:
            notion.pages.create(
                parent={"database_id": database_id},
                properties={
                    "Name": {
                        "title": [{"text": {"content": title}}],
                    },
                    "Type": {"select": {"name": "Новость"}},
                    "Source": {
                        "rich_text": [{
                            "text": {"content": _notion_text(article.get("source", ""))},
                        }],
                    },
                    "Date": {"date": {"start": date_iso}},
                    "Status": {"select": {"name": "Свежее"}},
                },
            )
            created += 1
        except APIResponseError as exc:
            print(f"  [!] Notion — «{title[:60]}»: {exc}")
    return created


def main():
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise SystemExit(
            "Задайте ANTHROPIC_API_KEY в файле .env (см. .env.example)"
        )

    today = datetime.now()
    date_str = today.strftime("%d.%m.%Y")
    date_iso = today.strftime("%Y-%m-%d")
    print(f"Дайджест новостей Кипра — {date_str}\n")
    print("Загружаю новости...")
    articles = fetch_articles(RSS_FEEDS)
    print(f"Найдено статей: {len(articles)}\n")
    digest = make_digest(articles, api_key)
    print(digest)

    with open("digest_output.txt", "w", encoding="utf-8") as f:
        f.write(f"Дайджест {date_str}\n\n")
        f.write(digest)
    print("\nСохранено в digest_output.txt")

    print("Сохраняю статьи в Notion...")
    notion_count = save_articles_to_notion(articles, date_iso)
    print(f"Добавлено в Notion: {notion_count} из {len(articles)}")

    print("Отправляю на email...")
    send_digest_email(digest, date_str)
    print(f"Отправлено на {os.environ['DIGEST_TO_EMAIL']}")


if __name__ == "__main__":
    main()

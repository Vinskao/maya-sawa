"""New blog articles go to every channel with their Mermaid flowcharts drawn as square, phone-readable cards."""
from datetime import datetime, timezone

from maya_sawa.services.social import blog_social
from maya_sawa.services.social.post_text import build_post
from maya_sawa.services.social.runner import image_urls

ARTICLE = '''## 問題

```mermaid
flowchart TD
  A["Gateway"] --> B["RabbitMQ"]
  B --> C["Consumer"]
```

```python
print('not a diagram')
```

```mermaid
sequenceDiagram
  A->>B: hi
```
'''
SINCE = datetime(2026, 11, 30, tzinfo=timezone.utc)


def row(slug, date):
    return {'id': slug, 'title': f'標題 {slug}', 'description': '一句話說明這篇文章解決的問題。', 'publishDate': date,
            'tags': ['Software Engineering']}


def test_only_flowchart_blocks_are_taken_from_the_markdown():
    charts = blog_social.markdown_flowcharts(ARTICLE)
    assert len(charts) == 1 and charts[0].startswith('flowchart TD')


def test_sources_are_articles_published_since_the_cutoff_one_post_per_article():
    rows = [row('old-post', '2026-11-01T00:00:00+00:00'), row('new-post', '2026-12-01T09:00:00+08:00')]
    sources = blog_social.blog_sources(rows, SINCE)
    assert [s['id'] for s in sources] == ['blog:new-post:1']
    assert sources[0]['productType'] == 'blog' and sources[0]['revision'] == 1
    assert datetime.fromisoformat(sources[0]['updatedAt']).tzinfo is not None


def test_post_text_is_title_description_and_link_within_platform_limits():
    source = blog_social.blog_sources([row('new-post', '2026-12-01T09:00:00+08:00')], SINCE)[0]
    text = build_post(source, 'threads')
    assert text.startswith('標題 new-post') and 'https://tymultiverse.cc/work/new-post' in text
    assert len(text) <= 500


def test_images_are_one_square_card_per_diagram_page_or_a_title_card():
    source = blog_social.blog_sources([row('new-post', '2026-12-01T09:00:00+08:00')], SINCE)[0]
    urls = image_urls(source, read_article=lambda slug: {'content': ARTICLE, 'title': 't'})
    assert urls == ['https://tymultiverse.cc/maya-sawa/blog/social/cards/new-post/0.png']
    assert image_urls(source, read_article=lambda slug: {'content': 'no diagram', 'title': 't'}) == urls


def test_mobile_issues_flag_long_labels_but_big_charts_are_split_into_pages():
    assert blog_social.mobile_issues('flowchart TD\n  A["短"] --> B["也短"]') == []
    long = 'flowchart TD\n  A["這是一個非常非常非常長而且手機上一定看不清楚的標籤文字"] --> B["b"]'
    assert any('label' in issue for issue in blog_social.mobile_issues(long))
    assert any('flowchart' in issue for issue in blog_social.mobile_issues(''))


def test_daily_readings_are_not_blog_posts_for_social():
    """The daily market reading is published to the blog every morning; it is not a technical article."""
    daily = {**row('daily-reading-2026-12-01', '2026-12-01T01:00:00+00:00'), 'tags': ['Quant Finance', 'Daily Reading']}
    assert blog_social.blog_sources([daily], SINCE) == []

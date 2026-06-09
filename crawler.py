"""
一个实用的网页爬虫工具
- 支持指定深度递归爬取
- 自动遵守 robots.txt
- 请求频率控制
- 结果导出 JSON/CSV
"""

import argparse
import csv
import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class PageResult:
    url: str
    title: str
    status_code: int
    text_length: int
    links: list[str] = field(default_factory=list)
    error: Optional[str] = None


class WebCrawler:
    def __init__(
        self,
        start_url: str,
        max_depth: int = 2,
        max_pages: int = 50,
        delay: float = 1.0,
        same_domain_only: bool = True,
        timeout: int = 10,
    ):
        self.start_url = start_url
        self.domain = urlparse(start_url).netloc
        self.max_depth = max_depth
        self.max_pages = max_pages
        self.delay = delay
        self.same_domain_only = same_domain_only
        self.timeout = timeout

        self.visited: set[str] = set()
        self.results: list[PageResult] = []
        self.robots: Optional[RobotFileParser] = None
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (compatible; PyCrawler/1.0; "
                    "+https://github.com/zichenfan/py-crawler)"
                )
            }
        )

    def _load_robots(self):
        """加载并解析 robots.txt"""
        robots_url = urljoin(self.start_url, "/robots.txt")
        self.robots = RobotFileParser()
        self.robots.set_url(robots_url)
        try:
            self.robots.read()
            logger.info(f"已加载 robots.txt: {robots_url}")
        except Exception:
            logger.warning(f"无法加载 robots.txt: {robots_url}，将忽略规则")
            self.robots = None

    def _can_fetch(self, url: str) -> bool:
        """检查是否允许爬取该 URL"""
        if self.robots is None:
            return True
        return self.robots.can_fetch(self.session.headers["User-Agent"], url)

    def _is_same_domain(self, url: str) -> bool:
        return urlparse(url).netloc == self.domain

    def _extract_links(self, soup: BeautifulSoup, base_url: str) -> list[str]:
        links = set()
        for tag in soup.find_all("a", href=True):
            href = tag["href"]
            absolute = urljoin(base_url, href)
            parsed = urlparse(absolute)
            # 只收集 http/https 链接，去除 fragment
            if parsed.scheme in ("http", "https"):
                clean = absolute.split("#")[0]
                if self.same_domain_only and not self._is_same_domain(clean):
                    continue
                links.add(clean)
        return list(links)

    def crawl(self) -> list[PageResult]:
        """开始爬取"""
        self._load_robots()

        # BFS: (url, depth)
        queue: deque[tuple[str, int]] = deque([(self.start_url, 0)])

        while queue and len(self.visited) < self.max_pages:
            url, depth = queue.popleft()

            if url in self.visited:
                continue
            if depth > self.max_depth:
                continue
            if not self._can_fetch(url):
                logger.info(f"robots.txt 禁止: {url}")
                continue

            logger.info(f"[深度 {depth}] 爬取: {url}")
            self.visited.add(url)

            result = self._fetch_page(url)
            self.results.append(result)

            # 将新发现的链接加入队列
            if depth < self.max_depth and result.status_code == 200:
                for link in result.links:
                    if link not in self.visited:
                        queue.append((link, depth + 1))

            time.sleep(self.delay)

        logger.info(f"爬取完成，共访问 {len(self.results)} 个页面")
        return self.results

    def _fetch_page(self, url: str) -> PageResult:
        try:
            resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            title = soup.title.string.strip() if soup.title else ""
            links = self._extract_links(soup, url)
            return PageResult(
                url=resp.url,
                title=title,
                status_code=resp.status_code,
                text_length=len(resp.text),
                links=links,
            )
        except requests.RequestException as e:
            logger.error(f"请求失败 {url}: {e}")
            return PageResult(url=url, title="", status_code=0, text_length=0, error=str(e))

    def to_dicts(self) -> list[dict]:
        return [
            {"url": r.url, "title": r.title, "status_code": r.status_code,
             "text_length": r.text_length, "link_count": len(r.links), "error": r.error}
            for r in self.results
        ]

    def save_json(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dicts(), f, ensure_ascii=False, indent=2)
        logger.info(f"结果已保存 → {path}")

    def save_csv(self, path: str):
        data = self.to_dicts()
        if not data:
            return
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[0].keys())
            writer.writeheader()
            writer.writerows(data)
        logger.info(f"结果已保存 → {path}")


def main():
    parser = argparse.ArgumentParser(description="网页爬虫工具")
    parser.add_argument("url", help="起始 URL")
    parser.add_argument("-d", "--depth", type=int, default=2, help="最大爬取深度 (默认: 2)")
    parser.add_argument("-n", "--max-pages", type=int, default=50, help="最大页面数 (默认: 50)")
    parser.add_argument("--delay", type=float, default=1.0, help="请求间隔秒数 (默认: 1.0)")
    parser.add_argument("--no-same-domain", action="store_true", help="允许跨域名爬取")
    parser.add_argument("-o", "--output", default="results.json", help="输出文件名")
    parser.add_argument("--csv", action="store_true", help="输出 CSV 格式")
    args = parser.parse_args()

    crawler = WebCrawler(
        start_url=args.url,
        max_depth=args.depth,
        max_pages=args.max_pages,
        delay=args.delay,
        same_domain_only=not args.no_same_domain,
    )
    crawler.crawl()

    if args.csv:
        crawler.save_csv(args.output)
    else:
        crawler.save_json(args.output)


if __name__ == "__main__":
    main()

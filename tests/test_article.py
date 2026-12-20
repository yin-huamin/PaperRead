import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from paperread import article, render, config  # noqa: E402


SAMPLE = """## 题目
Nature Communications | Argo：一个用于测试的中文题目

## 导读
这是导读第一段，==重点是这句话==。

## 文献信息
- **论文题目**：A test paper
- **发布日期**：2025年02月
- **期刊**：Nature Communications
- **作者**：Alice、Bob
- **主要单位**：某大学
- **DOI**：10.1038/s41467-025-57088-y

## 摘要概述
这是摘要。

## 研究方法
**1. 第一步**
这是方法正文。

## 主要研究结果
**1. 第一个结果**
**这是第一个结果。**
这是结果正文，==关键数字 0.19%==。

[[FIG:1|第一个结果的图]]

**2. 第二个结果**
这是第二个结果。

## 创新点
1. **创新一。** 说明一。
2. **创新二。** 说明二。

## 局限性
1. **局限一。** 说明一。

## 结语
结语内容。
"""


class TestArticleParsing(unittest.TestCase):
    def setUp(self):
        self.parsed = article.parse_article(SAMPLE, fallback_title="fallback")

    def test_sections_and_title(self):
        self.assertTrue(article.section_title_order_present(self.parsed))
        self.assertEqual(self.parsed["title"], "Nature Communications | Argo：一个用于测试的中文题目")
        self.assertEqual(self.parsed["doi"], "10.1038/s41467-025-57088-y")
        self.assertEqual(self.parsed["fields"]["作者"], "Alice、Bob")

    def test_warnings_empty_for_complete_sample(self):
        self.assertEqual(self.parsed["warnings"], [])

    def test_figure_markers(self):
        self.assertEqual(article.figure_markers("[[FIG:1|图注]] [[FIG:2]]"), [(1, "图注"), (2, "")])
        self.assertEqual(article.referenced_figures(SAMPLE), [1])

    def test_missing_sections_warn(self):
        parsed = article.parse_article("## 题目\nX | Y\n\n## 导读\n只有导读")
        self.assertIn("主要研究结果", parsed["missing_sections"])
        self.assertTrue(any("缺少栏目" in w for w in parsed["warnings"]))

    def test_doi_from_url(self):
        self.assertEqual(article.extract_doi("https://doi.org/10.1038/s41467-025-57088-y"), "10.1038/s41467-025-57088-y")


class TestRender(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load_config()

    def _render(self, mode="preview", nums=(1,)):
        def resolver(n):
            return "data:image/jpeg;base64,AAAA" if mode == "copy" else f"/img/{n}.png"
        return render.render_article(SAMPLE, self.cfg, set(nums), resolver, mode=mode)

    def test_render_styles(self):
        res = self._render()
        html = res["html"]
        self.assertIn('color: rgb(64, 118, 0)', html)
        self.assertIn('font-size: 17px', html)
        self.assertIn('font-size: 15px', html)
        self.assertIn('font-size: 14px; color: rgb(136, 136, 136)', html)
        self.assertIn('color: rgb(255, 0, 0)', html)
        self.assertIn("图1 | 第一个结果的图", html)
        self.assertIn("声明：", html)
        self.assertNotIn("一个用于测试的中文题目</h2>", html)
        self.assertEqual(res["meta"]["original_url"], "https://doi.org/10.1038/s41467-025-57088-y")
        self.assertEqual(res["meta"]["digest"], res["meta"]["title"])

    def test_inline_escaping(self):
        html = render.render_inline("a < b & c > d **粗体** ==红字==")
        self.assertIn("a &lt; b &amp; c &gt; d", html)
        self.assertIn("<strong>粗体</strong>", html)
        self.assertIn("红字", html)
        self.assertNotIn("<b>", html)

    def test_copy_mode_uses_data_uri_and_skips_missing(self):
        res = self._render(mode="copy", nums=(1,))
        self.assertIn("data:image/jpeg;base64,AAAA", res["html"])
        # figure 2 is not referenced; figure 1 exists
        res2 = self._render(mode="copy", nums=())
        self.assertNotIn("<img", res2["html"])
        # A missing image must still leave its caption at the marker position.
        self.assertIn("图1 | 第一个结果的图", res2["html"])
        self.assertTrue(any("图1" in w for w in res2["warnings"]))

    def test_missing_image_keeps_caption_in_preview_and_copy(self):
        preview = self._render(mode="preview", nums=())
        self.assertNotIn("<img", preview["html"])
        self.assertIn("图1 | 第一个结果的图", preview["html"])
        copy = self._render(mode="copy", nums=())
        self.assertNotIn("<img", copy["html"])
        self.assertIn("图1 | 第一个结果的图", copy["html"])
        self.assertTrue(any("保留图注" in w for w in copy["warnings"]))

    def test_plain_text(self):
        text = render.plain_text_from_markdown(SAMPLE)
        self.assertIn("导读", text)
        self.assertIn("重点是这句话", text)
        self.assertNotIn("==", text)
        self.assertNotIn("[[FIG", text)

    def test_standalone_html(self):
        res = self._render(mode="copy")
        doc = render._standalone_html("测试标题", res["html"], self.cfg)
        self.assertTrue(doc.startswith("<!doctype html>"))
        self.assertIn("测试标题", doc)
        self.assertIn("Ethan", doc)


if __name__ == "__main__":
    unittest.main()

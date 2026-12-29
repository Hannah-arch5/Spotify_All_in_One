#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from generate_chunked_gemini_report import _generate_text


ROOT = Path(__file__).resolve().parents[1]
EPISODE_BLOCK_RE = re.compile(
    r"^####\s+情报\s+(\d+)[：:].*?(?=^####\s+情报\s+\d+[：:]|^##\s+第三部分)",
    re.DOTALL | re.MULTILINE,
)
SUMMARY_BLOCK_RE = re.compile(
    r"(^-\s*核心内容摘要[：:]\s*)(.*?)(?=^-\s*情报价值点[：:])",
    re.DOTALL | re.MULTILINE,
)
VALUE_BLOCK_RE = re.compile(
    r"(^-\s*情报价值点[：:]\s*)(.*?)(?=^-\s*关键金句\s*/\s*结论[：:])",
    re.DOTALL | re.MULTILINE,
)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:markdown)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _compact_brief(brief: str) -> str:
    heading = re.search(r"^####\s+情报\s+\d+[：:].*$", brief, re.MULTILINE)
    title = re.search(r"^- 原始标题[：:]\s*(.+)$", brief, re.MULTILINE)
    summary = re.search(r"^- 核心内容摘要[：:]\s*(.*?)(?=\n-\s+情报价值点|\Z)", brief, re.DOTALL | re.MULTILINE)
    value = re.search(r"^- 情报价值点[：:]\s*(.*?)(?=\n-\s+关键金句|\Z)", brief, re.DOTALL | re.MULTILINE)
    quote = re.search(r"^- 关键金句\s*/\s*结论[：:]\s*(.*?)(?=\n-\s+证据锚点|\Z)", brief, re.DOTALL | re.MULTILINE)
    parts = []
    if heading:
        parts.append(heading.group(0).strip())
    if title:
        parts.append(f"原始标题：{title.group(1).strip()}")
    if summary:
        parts.append("核心内容摘要：" + re.sub(r"\s+", " ", summary.group(1)).strip()[:1600])
    if value:
        parts.append("情报价值点：" + re.sub(r"\s+", " ", value.group(1)).strip()[:900])
    if quote:
        parts.append("关键金句：" + re.sub(r"\s+", " ", quote.group(1)).strip()[:700])
    return "\n".join(parts)


def _normalize_brief(brief: str, episode: dict) -> str:
    """Restore locked metadata and remove transcript speaker labels before assembly."""
    heading = re.search(r"(?m)^####[ \t]+[^：:\n]+[：:]\s*([^\n]*)$", brief)
    if heading and episode.get("index") is not None:
        brief = (
            brief[:heading.start()]
            + f"#### 情报 {int(episode['index'])}：{heading.group(1).strip()}"
            + brief[heading.end():]
        )
    title_line = f"- 原始标题：{str(episode.get('episode_title') or '').strip()}"
    publisher_line = f"- 来源与发布者：Spotify | {str(episode.get('podcast_title') or '').strip()}"
    brief = re.sub(
        r"(?m)^-[ \t]*来源与[ \t]*\n[ \t]*\n[ \t]*发布者[：:][^\n]*$",
        publisher_line,
        brief,
    )
    brief = re.sub(
        r"(?m)^-[ \t]*来源与发布者[：:][^\n]*如 transcript 中无法确认[^\n]*$",
        publisher_line,
        brief,
    )
    if re.search(r"^- 原始标题[：:].*$", brief, re.MULTILINE):
        brief = re.sub(r"^- 原始标题[：:].*$", title_line, brief, count=1, flags=re.MULTILINE)
    else:
        brief = re.sub(
            r"(^####\s+情报\s+\d+[：:].*$)",
            rf"\1\n\n{title_line}",
            brief,
            count=1,
            flags=re.MULTILINE,
        )
    late_arrival_note = str(episode.get("late_arrival_note") or "").strip()
    if late_arrival_note and f"- 窗口说明：{late_arrival_note}" not in brief:
        brief = brief.replace(title_line, f"{title_line}\n- 窗口说明：{late_arrival_note}", 1)
    verified_url = str(
        episode.get("spotify_episode_url") or episode.get("rss_episode_url")
        or episode.get("audio_url") or ""
    ).strip()
    if verified_url:
        link_line = f"- 原始链接：{verified_url}"
        if re.search(r"(?m)^- 原始链接[：:].*$", brief):
            brief = re.sub(r"(?m)^- 原始链接[：:].*$", lambda _: link_line, brief, count=1)
        else:
            brief = brief.replace(title_line, f"{title_line}\n{link_line}", 1)
    brief = re.sub(
        r"^(\s*- \[[^\]]+\]\s+)(?:Speaker\s*\d+|发言者\s*\d*)[：:]\s*",
        r"\1",
        brief,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    brief = re.sub(r"([（(])\s*\n\s*\n\s*([A-Za-z])", r"\1\2", brief)
    brief = re.sub(r"([^\n])-\s*证据锚点[：:]", r"\1\n- 证据锚点：", brief)
    transcript_segments = ((episode.get("transcript") or {}).get("segments") or [])
    if transcript_segments and all(not row.get("timestamp") or row.get("timestamp") == "unknown" for row in transcript_segments):
        brief = re.sub(r"(?m)^(\s*-\s*)\[\d+(?::\d+){1,2}\]\s*", r"\1", brief)
    if "\n- 证据锚点：" in brief:
        quote_part, evidence_part = brief.split("\n- 证据锚点：", 1)
        if "- 关键金句 / 结论：" in quote_part:
            quote_head, quote_body = quote_part.split("- 关键金句 / 结论：", 1)
            quote_body = re.sub(
                r"(?m)^[ \t]*\*([^*\n]+)\*[ \t]*\n[ \t]*\*([^*\n]+)\*[ \t]*$",
                lambda match: (
                    f"  - {match.group(1)}\n    *{match.group(2)}*"
                    if len(re.findall(r"[\u4e00-\u9fff]", match.group(1)))
                    < len(re.findall(r"[\u4e00-\u9fff]", match.group(2)))
                    else match.group(0)
                ),
                quote_body,
            )
            formatted_lines = []
            pending_source_language = None
            for line in quote_body.splitlines(keepends=True):
                bullet = re.match(r"^([ \t]*)-[ \t]+(.+?)(\n?)$", line)
                if bullet:
                    content = bullet.group(2).strip()
                    italic = re.fullmatch(r"\*([^*]+)\*", content)
                    words = italic.group(1) if italic else content
                    language = "zh" if len(re.findall(r"[\u4e00-\u9fff]", words)) > len(re.findall(r"[A-Za-z]+", words)) else "en"
                    if italic and pending_source_language and language != pending_source_language:
                        formatted_lines.append(f"    *{words}*{bullet.group(3)}")
                        pending_source_language = None
                    else:
                        formatted_lines.append(f"  - {words}{bullet.group(3)}")
                        pending_source_language = language
                else:
                    formatted_lines.append(line)
                    if re.match(r"^[ \t]+\*[^*\n]+\*[ \t]*$", line):
                        pending_source_language = None
            quote_body = "".join(formatted_lines)
            if not re.search(r"(?m)^[ \t]+\*[^*\n]+\*[ \t]*$", quote_body):
                for source in re.findall(r"(?m)^[ \t]+-[ \t]+([^\n]+)$", quote_body):
                    source = source.strip()
                    anchor = re.search(
                        r"(?m)^[ \t]+-[ \t]+(?:\[[^\]]+\][ \t]+)?\*?" + re.escape(source)
                        + r"\*?[ \t]*\n([ \t]+\*[^*\n]+\*)",
                        evidence_part,
                    )
                    if anchor:
                        quote_body = f"\n  - {source}\n{anchor.group(1)}"
                        break
            quote_part = quote_head + "- 关键金句 / 结论：" + quote_body
        if transcript_segments and all(not row.get("timestamp") or row.get("timestamp") == "unknown" for row in transcript_segments):
            evidence_lines = evidence_part.splitlines(keepends=True)
            verified_lines = []
            skip_translation = False
            for line in evidence_lines:
                if skip_translation and re.match(r"^[ \t]+\*[^*\n]+\*[ \t]*$", line):
                    skip_translation = False
                    continue
                skip_translation = False
                anchor = re.match(r"^([ \t]+)-[ \t]+(?:\[[^\]]+\][ \t]+)?\*?([^*\n]+)\*?(\n?)$", line)
                if not anchor:
                    verified_lines.append(line)
                    continue
                source = anchor.group(2).strip()
                paragraph = next(
                    (index for index, row in enumerate(transcript_segments, 1) if source.casefold() in str(row.get("text") or "").casefold()),
                    None,
                )
                if paragraph is None:
                    skip_translation = True
                    continue
                verified_lines.append(f"{anchor.group(1)}- [原文段落 {paragraph}] *{source}*{anchor.group(3)}")
            evidence_part = "".join(verified_lines)
        brief = quote_part + "\n- 证据锚点：" + evidence_part
    def standardize_long_minutes(match: re.Match[str]) -> str:
        minutes = int(match.group(1))
        return f"[{minutes // 60}:{minutes % 60:02d}:{match.group(2)}]" if minutes >= 60 else match.group(0)
    brief = re.sub(r"\[(\d{2,}):(\d{2})\]", standardize_long_minutes, brief)
    return brief


def _synthesis_prompt(run_id: str, report_date: str, report_window: dict, compact_briefs: list[str]) -> str:
    joined = "\n\n---\n\n".join(compact_briefs)
    return f"""你是播客情报研报主编。请基于以下已经完成的 episode brief 摘要，生成最终研报中除第二部分之外的综合内容。

硬性要求：
- 只输出 Markdown。
- 第一行必须是一级标题 `# 中文标题 (English Title)`。标题必须是一句自然、完整、建设性的总结判断，让读者一眼抓住本期研报重点。禁止用冒号拼接两组概念，禁止使用“范式”、“重构”、“重塑”、“奇点”等抽象宏大词作为主干。不要使用日期、run id、窗口信息或“Spotify 播客情报研报”作为主标题。不得用未经独立核验的间谍、犯罪、政治动机或高管人事叙述作为主标题的已证实前提。
- 必须输出且只输出这些部分：一级标题、`## 第一部分：摘要 (Summary)`、`## 第三部分：跨节目专题分析 (Cross-Episode Thematic Analysis)`、`## 第四部分：第二层思维 (Second-Order Thinking)`、`## 第五部分：结论与战略意义 (Conclusion and Strategic Implications)`。
- 不要输出第二部分；第二部分会由系统用已审核的逐集 brief 原文拼接。
- 第一部分约 700-900 字，必须给出本窗口整体重点。
- 第一部分以三至四个跨节目判断组织，禁止逐集回顾。主标题用一个可操作的完整判断概括重点，避免“价值重塑”“深度洞察”等抽象词堆叠。
- 不要从本期节目数量或共现关系推断“AI 正在重塑一切”。非 AI 节目只在有明确共同机制时作比较，不得硬塞进 AI 主题。
- 第三部分必须做真正的跨节目专题分析，抽出贯穿多集的结构性主题，不要按 episode 逐个总结。
- 第四部分必须提出跨节目抽象判断和背后机制，不要复述单集内容。
- 第五部分必须形成统一战略判断，不要写成泛泛建议清单。
- 每个主题先指出两集以上材料中可核对的具体动作、成本、约束或反例，再解释跨集机制和什么证据会推翻该判断。不要反复使用“深刻重塑”“范式转移”“核心竞争力”“积极拥抱”等空泛语句。
- 明确区分技术演示、公司自述、受访者预测、未经独立核验的数字和研报自己的推论。不得把个人推测写成既成事实；例如融资、药物、模型安全、就业和地缘政治判断均需要范围或条件。
- 凡涉及具体人物、公司、犯罪、政治动机或其他未经独立核验的争议叙述，必须明确归因于节目、嘉宾或所援引报道；不得将其作为综合结论的已证实事实前提。
- 对数学突破、加密体系受威胁或监管措施的讨论，严格区分理论进展、节目转述、可复现漏洞与已实施政策。不得把“可能帮助研究破解加密的数学问题”写成“已经发现可用的解密漏洞”，也不得把“据报道正在考虑限制”写成“已实施限制”。当 brief 自身没有独立验证材料时，只把相关情节作为待核验的风险情景，不用它主导主标题、跨集机制或企业行动。
- 第五部分只给能够指定负责人、先后依赖、退出条件和可测指标的行动。不要编造 6-12 个月/1-3 年/3-5 年等统一时间表，也不要建议所有企业自建数据中心或所有国家设立同一种机构。
- 第三、四、五部分各展开至少三个主题，每个主题至少两段，分别讲清证据关联、作用机制、边界条件及决策含义；不能以几个抽象词或一句话建议代替分析。第五部分还必须写出行动先后顺序、资源约束和可衡量的验证指标。
- 深度要求：对齐近期已接受研报，第三部分约1600-2000汉字、第四部分约1000-1400汉字、第五部分约1200-1600汉字。用材料里的具体机制和相反观点支撑推论，不用重复和空泛口号凑字数。不要把开放必胜、技术进步必然改善福利、私人分配等同公共问责等未经证明的判断写成事实。
- 主标题禁止使用“范式跃迁”“范式重塑”“结构性重塑”“价值重塑”“深度洞察”等抽象词拼接。标题必须写成完整、建设性、可执行的判断句，明确本期最重要的行动方向和要解决的矛盾。
- 小标题和正文中的关键判断使用加粗，不能把小标题写成斜体。分清受访者主张、个案与研报推论，争议性叙述不得写成已验证的事实；不能凭空补充数据或把不同集的背景拼成一个事实。
- 所有日期和语境以 Report Date / Report Window 为准，不要使用当前生成时间。

Run ID: {run_id}
Report Date: {report_date}
Report Window: {json.dumps(report_window, ensure_ascii=False)}

Episode brief 摘要：

{joined}
"""


def _section_prompt(
    run_id: str,
    report_date: str,
    report_window: dict,
    compact_briefs: list[str],
    section_key: str,
) -> str:
    joined = "\n\n---\n\n".join(compact_briefs)
    requirements = {
        "title_first": """只输出一级标题和 `## 第一部分：摘要 (Summary)`。第一行必须严格以 `# ` 开头，写一条自然完整的中文总结句并在同一行附英文翻译；禁止另写加粗的伪标题。标题必须建设性、观点明确，禁止日期、run id、“Spotify 播客情报研报”以及“范式跃迁/范式重塑/结构性重塑/价值重塑/深度洞察”等抽象拼词。摘要写 700-900 汉字，以三至四个跨节目判断组织，覆盖本期最重要的共同机制、主要矛盾、边界和决策方向，禁止逐集回顾。争议叙述必须明确归因，不能作为已核实事实或标题前提。""",
        "third": """只输出 `## 第三部分：跨节目专题分析 (Cross-Episode Thematic Analysis)`。写 1600-2000 汉字，绝对不得超过 2000 汉字，至少三个主题。先连接两集以上可核对的具体动作、成本、约束或反例，再解释跨集机制、边界条件、决策含义以及什么证据会推翻判断。不得按 episode 逐个总结。争议叙述必须明确归因，不能作为已核实事实。输出前计算本部分字数；若超过 2000 汉字，必须先压缩再回答。""",
        "fourth": """只输出 `## 第四部分：第二层思维 (Second-Order Thinking)`。写 1000-1400 汉字，至少三个主题。提出跨节目二阶效应、反馈回路、利益冲突与失败模式；区分受访者主张、个案和研报推论，说明不确定性及反证条件，不得复述单集内容。争议叙述必须明确归因，不能作为已核实事实或推论前提。""",
        "fifth": """只输出 `## 第五部分：结论与战略意义 (Conclusion and Strategic Implications)`。写 1200-1600 汉字，绝对不得超过 1600 汉字。必须恰好写三个独立主题，依次使用一行 `**主题一：自然小标题**`、`**主题二：自然小标题**`、`**主题三：自然小标题**`。每个主题写两个完整自然段，总计约 400-500 汉字：第一段形成有证据和边界的跨节目战略判断；第二段把负责人、先后依赖、资源约束、退出条件和可测指标整合成连贯正文。禁止编造固定时间表、预算比例或绩效阈值；材料没有数字时使用可观察的趋势或比较指标。争议叙述须归因且不能作为已证实结论。输出前确认三个主题齐全、正文总量达标且最后一句完整结束。""",
    }[section_key]
    return f"""你是播客情报研报主编。请只基于下列 episode brief 摘要完成指定部分，不得添加 brief 之外的事实。

{requirements}

共同硬规则：只输出 Markdown；五大部分标题使用 `##`，部分内部的小标题只能写成独立的 `**加粗小标题**`，不得使用 `##`、`###` 或斜体；关键判断用加粗；使用具体材料与相反观点支撑推论；不得把公司自述、预测、未经独立核验的数字或争议叙述写成事实。不要输出 Run ID、Report Date、Word Count、“第X部分完”等内部自检或收尾文字。所有日期语境以 Report Date / Report Window 为准。输出前自检字数、主题数与每主题两段结构，不足时先扩写再回答。

任何提及未经独立核验的争议事件的句子都必须明确归因于节目、嘉宾或援引报道，不得将其作为综合结论的已证实事实前提。

Run ID: {run_id}
Report Date: {report_date}
Report Window: {json.dumps(report_window, ensure_ascii=False)}

Episode brief 摘要：

{joined}
"""


def _split_synthesis(text: str) -> tuple[str, str, str, str, str]:
    text = _strip_code_fences(text)
    title_match = re.search(r"^#\s+.+$", text, re.MULTILINE)
    if not title_match:
        raise SystemExit("Synthesis output missing H1 title.")
    title = title_match.group(0).strip()

    def section(name: str, next_names: list[str]) -> str:
        next_pattern = "|".join(re.escape(item) for item in next_names)
        pattern = rf"(^##\s+{re.escape(name)}.*?)(?=^##\s+(?:{next_pattern})|\Z)"
        match = re.search(pattern, text, re.DOTALL | re.MULTILINE)
        if not match:
            raise SystemExit(f"Synthesis output missing {name}.")
        return match.group(1).strip()

    first = section("第一部分", ["第三部分", "第四部分", "第五部分"])
    third = section("第三部分", ["第四部分", "第五部分"])
    fourth = section("第四部分", ["第五部分"])
    fifth = section("第五部分", [])
    return title, first, third, fourth, fifth


def _synthesis_issues(parts: tuple[str, str, str, str, str]) -> list[str]:
    title, first, third, fourth, fifth = parts
    issues: list[str] = []
    issues.extend(_title_issues(title))
    if any(term in title for term in ["范式", "重构", "重塑", "奇点", "深度洞察"]):
        issues.append(f"主标题仍含抽象拼词：{title}")
    if "：" in title.split("(", 1)[0] or ":" in title.split("(", 1)[0]:
        issues.append(f"主标题仍使用冒号拼接概念：{title}")
    for label, section, minimum, maximum in [
        ("第一部分", first, 650, 1200),
        ("第三部分", third, 1400, 2400),
        ("第四部分", fourth, 900, 1800),
        ("第五部分", fifth, 1000, 2100),
    ]:
        if len(section) < minimum:
            issues.append(f"{label}当前 {len(section)} 字，最低要求 {minimum} 字")
        if len(section) > maximum:
            issues.append(f"{label}当前 {len(section)} 字，最高接受 {maximum} 字")
    fifth_theme_count = len(re.findall(r"(?m)^\*\*主题(?:[一二三四五六]+|\d+)[：:][^*\n]+\*\*\s*$", fifth))
    if fifth_theme_count < 3:
        issues.append(f"第五部分独立主题仅 {fifth_theme_count} 个，至少需要 3 个")
    if re.search(r"(?m)^\*\*主题(?:[一二三四五六]+|\d+)[：:]\s*(?:\.{3}|…+)\s*\*\*$", fifth):
        issues.append("第五部分主题标题仍是省略号占位符")
    if re.search(r"未来\s*\d+\s*[–—-]\s*\d+\s*(?:个?月|年)", fifth):
        issues.append("第五部分包含无材料依据的统一未来时间表")
    if re.search(
        r"(?:必须|至少|超过|不低于|预留|退出条件).{0,16}"
        r"(?:百分之[零一二三四五六七八九十百千\d]+|\d+(?:\.\d+)?\s*%|[零一二三四五六七八九十百千\d]+\s*(?:个月|季度))",
        fifth,
    ) or re.search(r"预算的?\s*\d+%|留存率[^。；\n]{0,20}\d+%|效率提升[^。；\n]{0,20}\d+%", fifth):
        issues.append("第五部分包含无材料依据的固定预算、绩效阈值或期限指令")
    if not re.search(r"[。！？.!?][*）)]*\s*$", fifth):
        issues.append("第五部分结尾不完整，疑似被截断")
    return issues


def _extract_targeted_section(text: str, section_key: str) -> tuple[str | None, str]:
    text = _strip_code_fences(text)
    if section_key == "title_first":
        title_match = re.search(r"^#\s+.+$", text, re.MULTILINE)
        section_match = re.search(r"^##\s+第一部分[^\n]*", text, re.MULTILINE)
        if not title_match or not section_match:
            raise SystemExit("Targeted title/first-section output is incomplete.")
        next_section = re.search(r"^##\s+", text[section_match.end():], re.MULTILINE)
        section_end = section_match.end() + next_section.start() if next_section else len(text)
        return title_match.group(0).strip(), text[section_match.start():section_end].strip()
    label = {"third": "第三部分", "fourth": "第四部分", "fifth": "第五部分"}[section_key]
    section_match = re.search(rf"^##\s+{label}.*\Z", text, re.DOTALL | re.MULTILINE)
    if not section_match:
        raise SystemExit(f"Targeted {label} output is incomplete.")
    return None, section_match.group(0).strip()


def _repair_synthesis_parts(
    parts: tuple[str, str, str, str, str],
    issues: list[str],
    *,
    run_id: str,
    report_date: str,
    report_window: dict,
    compact_briefs: list[str],
    chunk_dir: Path,
    model: str,
    timeout: int,
) -> tuple[str, str, str, str, str]:
    title, first, third, fourth, fifth = parts
    section_map = {
        "第一部分": "title_first",
        "第三部分": "third",
        "第四部分": "fourth",
        "第五部分": "fifth",
    }
    for label, section_key in section_map.items():
        needs_repair = any(issue.startswith(label) for issue in issues)
        if section_key == "title_first":
            needs_repair = needs_repair or any(issue.startswith("主标题") for issue in issues)
        if not needs_repair:
            continue
        if section_key == "title_first":
            cached_title_first = chunk_dir / "synthesis-title_first-latest.md"
            if cached_title_first.exists():
                try:
                    cached_title, cached_first = _extract_targeted_section(
                        cached_title_first.read_text(encoding="utf-8"), "title_first"
                    )
                    candidate = (cached_title or title, cached_first, third, fourth, fifth)
                    cached_issues = _synthesis_issues(candidate)
                    if not any(issue.startswith("第一部分") for issue in cached_issues):
                        title, first = candidate[0], candidate[1]
                        issues = [issue for issue in issues if not issue.startswith("第一部分")]
                        issues = [issue for issue in issues if not issue.startswith("主标题")]
                        issues.extend(issue for issue in cached_issues if issue.startswith("主标题"))
                except SystemExit:
                    pass
        if section_key == "title_first" and not any(issue.startswith("第一部分") for issue in issues):
            cached_title_path = chunk_dir / "synthesis-title-latest.md"
            if cached_title_path.exists():
                cached_title = cached_title_path.read_text(encoding="utf-8").strip()
                if not _title_issues(cached_title):
                    title = cached_title
                    continue
            title_prompt = f"""你是播客情报研报主编。只输出一个 Markdown 一级标题，不要解释。

用一句自然、完整的总结性判断概括下面摘要的共同发现，并在末尾用括号给出自然英文翻译。禁止日期、冒号、面向读者的“应/必须/需要”指令，以及“范式”“重塑”“重构”“奇点”“深度洞察”等抽象拼词。未经独立核验的争议不能作为标题前提。格式严格为：`# 中文总结性判断 (Natural English Translation)`。

摘要：
{first}
"""
            title_issues: list[str] = []
            for _ in range(2):
                candidate = _strip_code_fences(_generate_text(
                    title_prompt + (("\n上一版问题：" + "；".join(title_issues)) if title_issues else ""),
                    model=model,
                    max_output_tokens=1024,
                    temperature=0.2,
                    timeout=timeout,
                ))
                match = re.search(r"^#\s+.+$", candidate, re.MULTILINE)
                new_title = match.group(0).strip() if match else ""
                title_issues = _title_issues(new_title) if new_title else ["未输出 Markdown 一级标题"]
                if not title_issues:
                    title = new_title
                    (chunk_dir / "synthesis-title-latest.md").write_text(title + "\n", encoding="utf-8")
                    break
            if title_issues:
                raise SystemExit("Gemini title failed quality gates: " + "; ".join(title_issues))
            continue
        cached_path = chunk_dir / f"synthesis-{section_key}-latest.md"
        revision_source = ""
        if cached_path.exists():
            try:
                revision_source = cached_path.read_text(encoding="utf-8")
                cached_title, cached_section = _extract_targeted_section(revision_source, section_key)
                if section_key == "title_first":
                    revision_source = f"{cached_title}\n\n{cached_section}"
                candidate = [title, first, third, fourth, fifth]
                target_index = {"title_first": 1, "third": 2, "fourth": 3, "fifth": 4}[section_key]
                candidate[target_index] = cached_section
                if cached_title:
                    candidate[0] = cached_title
                cached_issues = _synthesis_issues(tuple(candidate))
                still_bad = any(issue.startswith(label) for issue in cached_issues)
                if section_key == "title_first":
                    still_bad = still_bad or any(issue.startswith("主标题") for issue in cached_issues)
                if not still_bad:
                    title, first, third, fourth, fifth = candidate
                    continue
            except SystemExit:
                revision_source = ""
        if section_key == "title_first" and any(issue.startswith("第一部分") for issue in issues):
            rejected_first = chunk_dir / "synthesis-title_first-rejected.md"
            revision_source = (
                rejected_first.read_text(encoding="utf-8")
                if rejected_first.exists() else f"{title}\n\n{first}"
            )
        if section_key == "fifth" and any(issue.startswith("第五部分") for issue in issues):
            rejected_fifth = chunk_dir / "synthesis-fifth-rejected.md"
            revision_source = rejected_fifth.read_text(encoding="utf-8") if rejected_fifth.exists() else fifth
        if revision_source:
            limits = {
                "title_first": "第一行必须是 `# 中文完整总结句 (Natural English Translation)`；第二行必须是 `## 第一部分：摘要 (Summary)`，其后只写摘要，不要输出第二至第五部分。保留原稿有证据支撑的共同判断。标题是一句自然的总结性判断，禁止‘重构’‘重塑’‘范式’‘奇点’‘深度洞察’、冒号、分号和读者指令。第一部分只写三个自然段，每段最多260个非空白中文字符，正文合计700-780字；删除重复细节，不要添加新事实。未经独立核验的争议不能作为标题或事实判断的前提。",
                "third": "保留跨集机制和边界，将本部分连同标题与Markdown标记压缩到1400-2200字符。",
                "fourth": "保留至少三个跨集二阶机制、相反证据和行动含义，写成三个有具体证据与边界的独立主题，每个主题至少两段；本部分连同标题与Markdown标记写到1300-1600字符，不得短于1100字符。节目预测和动机指控只能明确归属于嘉宾，不得当作事实。",
                "fifth": "保留原稿有材料支撑的分析，写恰好三个独立主题，标题逐行严格写成**主题一：...**、**主题二：...**、**主题三：...**。每个主题写两段、每段约200-250汉字：先解释跨节目机制和适用边界，再说明负责人、依赖、退出条件和可观察的验证指标。正文总计1200-1600汉字，不得低于1200字。可使用下方同一期已审核分集摘要补足具体依据。删除原稿中无材料依据的30%替代率、3个月期限、投诉归零等数值或绝对化退出条件；不要换成其他编造的百分比、固定月数、预算份额或绩效阈值。验证指标只写实际可观察的变化和相对比较，不给统一达标数字。",
            }
            source_briefs = ""
            if (section_key == "title_first" and len(revision_source) < 850) or (section_key == "fifth" and len(revision_source) < 1000):
                source_briefs = "\n\n同一期已审核分集摘要（只用于补足有来源的机制）：\n" + "\n\n".join(compact_briefs)
            targeted = _generate_text(
                "你是播客研报主编。只编辑以下Gemini原稿，不添加本期材料之外的事实。只输出修订后的指定标题和正文，不输出说明、字数统计或其他章节。保留可核查的具体机制、限制和判断，删去重复与空话。输出前逐字符核对长度与格式。\n\n"
                + limits[section_key] + "\n\n原稿：\n" + revision_source + source_briefs,
                model=model,
                max_output_tokens={"title_first": 4096, "third": 2600, "fourth": 2200, "fifth": 4096}[section_key],
                temperature=0.1,
                timeout=timeout,
            )
            targeted = _strip_code_fences(targeted)
            rejected_path = chunk_dir / f"synthesis-{section_key}-rejected.md"
            if section_key != "title_first":
                heading = {
                    "third": "## 第三部分：跨节目专题分析 (Cross-Episode Thematic Analysis)",
                    "fourth": "## 第四部分：第二层思维 (Second-Order Thinking)",
                    "fifth": "## 第五部分：结论与战略意义 (Conclusion and Strategic Implications)",
                }[section_key]
                if re.search(r"^##\s+", targeted, re.MULTILINE):
                    targeted = re.sub(r"^##\s+[^\n]+", heading, targeted, count=1, flags=re.MULTILINE)
                else:
                    targeted = heading + "\n\n" + targeted
            try:
                new_title, section = _extract_targeted_section(targeted, section_key)
            except SystemExit:
                rejected_path.write_text(targeted + "\n", encoding="utf-8")
                raise
            candidate = [title, first, third, fourth, fifth]
            target_index = {"title_first": 1, "third": 2, "fourth": 3, "fifth": 4}[section_key]
            candidate[target_index] = section
            if new_title:
                candidate[0] = new_title
            revision_issues = _synthesis_issues(tuple(candidate))
            relevant_issues = [
                issue for issue in revision_issues
                if issue.startswith(label)
            ]
            if section_key == "title_first" and relevant_issues:
                for _ in range(2):
                    targeted = _strip_code_fences(_generate_text(
                        "只重写以下一级双语主标题和第一部分摘要。保留原稿的有依据判断，"
                        "参考同一期已审核分集摘要补足缺少的跨节目机制、具体例子和适用边界，"
                        "不要填充空话或输出其他章节。第一部分正文只写三个自然段，"
                        "每段最多260个非空白中文字符，总计700-780字。"
                        "上一稿未通过：" + "；".join(relevant_issues)
                        + "\n\n上一稿：\n" + targeted + source_briefs,
                        model=model,
                        max_output_tokens=4096,
                        temperature=0.1,
                        timeout=timeout,
                    ))
                    new_title, section = _extract_targeted_section(targeted, section_key)
                    candidate[0] = new_title or title
                    candidate[target_index] = section
                    relevant_issues = [
                        issue for issue in _synthesis_issues(tuple(candidate))
                        if issue.startswith(label)
                    ]
                    if not relevant_issues:
                        break
            if relevant_issues:
                rejected_path.write_text(targeted + "\n", encoding="utf-8")
                raise SystemExit("Gemini revision failed quality gates: " + "; ".join(relevant_issues))
            cached_path.write_text(targeted, encoding="utf-8")
            if section_key == "title_first":
                title, first = new_title or title, section
            elif section_key == "third":
                third = section
            elif section_key == "fourth":
                fourth = section
            else:
                fifth = section
            continue
        section_token_limits = {
            "title_first": 2048,
            "third": 1400,
            "fourth": 2400,
            "fifth": 1400,
        }
        targeted = _generate_text(
            _section_prompt(run_id, report_date, report_window, compact_briefs, section_key),
            model=model,
            max_output_tokens=section_token_limits[section_key],
            temperature=0.2,
            timeout=timeout,
        )
        cached_path.write_text(targeted, encoding="utf-8")
        new_title, section = _extract_targeted_section(targeted, section_key)
        if section_key == "title_first":
            title, first = new_title or title, section
        elif section_key == "third":
            third = section
        elif section_key == "fourth":
            fourth = section
        else:
            fifth = section
    return title, first, third, fourth, fifth


def _title_issues(title: str) -> list[str]:
    issues: list[str] = []
    if re.search(r"20\d{2}|\b\d{6}\b|11月|岁末", title):
        issues.append("主标题含日期或时间标签")
    if any(term in title for term in ["范式", "重塑", "重构", "价值重塑", "深度洞察"]):
        issues.append("主标题含抽象拼词")
    chinese_title = title.split("(", 1)[0]
    if "：" in chinese_title or ":" in chinese_title:
        issues.append("主标题使用冒号拼接概念")
    if "唯有" in chinese_title or re.search(r"(?:开发者|企业|组织|决策者|投资者)(?:应|必须|需要)", chinese_title):
        issues.append("主标题写成了面向读者的行动指令")
    if not re.search(r"\([A-Za-z][^()\n]{8,}\)\s*$", title):
        issues.append("主标题缺少括号内英文翻译")
    return issues


def rewrite_title_only(package_dir: Path, *, model: str, timeout: int, title_note: str | None = None) -> Path:
    evidence = _read_json(package_dir / "transcript-evidence-full.json")
    run_id = evidence["run_id"]
    report_path = ROOT / "reports" / "markdown" / f"{run_id}-gemini-report.md"
    report = report_path.read_text(encoding="utf-8")
    first_match = re.search(r"^## 第一部分.*?(?=^## 第二部分)", report, re.DOTALL | re.MULTILINE)
    if not first_match:
        raise SystemExit("Existing report is missing the first section.")
    prompt = f"""你是播客情报研报主编。请只输出一个 Markdown 一级标题，不要解释。

标题必须用一句自然、完整的总结性判断概括本期最重要的共同发现，让读者一眼抓住研报重点，并在末尾用括号给出自然英文翻译。标题可以有明确观点，但不能写成“开发者/企业/组织/决策者/投资者应当、必须、需要……”之类面向读者的行动指令，也不能使用冒号连接名词短语。禁止日期、月份、run id、窗口信息、“Spotify 播客情报研报”，也禁止使用“范式”“重塑”“重构”“价值重塑”“深度洞察”等抽象拼词。不要堆叠“基座、脚本、霸权、系统性”等概念。格式严格为：`# 中文总结性判断 (Natural English Translation)`。

本期第一部分：
{first_match.group(0)}
"""
    if title_note:
        prompt += "\n本次标题修订要求：" + title_note + "\n"
    issues: list[str] = []
    title = ""
    for _ in range(2):
        candidate = _strip_code_fences(_generate_text(
            prompt + (("\n上一版问题：" + "；".join(issues)) if issues else ""),
            model=model,
            max_output_tokens=1024,
            temperature=0.2,
            timeout=timeout,
        ))
        match = re.search(r"^#\s+.+$", candidate, re.MULTILINE)
        title = match.group(0).strip() if match else ""
        issues = _title_issues(title) if title else ["未输出 Markdown 一级标题"]
        if not issues:
            break
    if issues:
        raise SystemExit("Gemini title failed quality gates: " + "; ".join(issues))
    report = re.sub(r"^#\s+.+$", title, report, count=1, flags=re.MULTILINE)
    report_path.write_text(report, encoding="utf-8")
    print(report_path)
    return report_path


def _episode_prose_prompt(items: dict[int, tuple[str, str]]) -> str:
    joined = "\n\n---\n\n".join(
        f"### 情报 {index}\n\n- 核心内容摘要：\n{summary}\n\n- 情报价值点：\n{value}"
        for index, (summary, value) in sorted(items.items())
    )
    return f"""你是播客情报研报编辑。请将下面已经由 Gemini 生成并通过事实核查的逐集内容编辑到指定字数范围；过长时压缩重复表达，过短时保留原文中更多具体信息。不得增加原文之外的事实，不得改变数字、节目归属、观点边界、限制条件和结论方向。

硬性要求：
- 只输出所提供的 `### 情报 N`、`- 核心内容摘要：`、`- 情报价值点：`，不得输出解释、标题、金句、证据锚点或其他字段。
- 每集核心内容摘要必须为 850-1050 个中文字符（忽略空白），本次请写成 3-4 个完整自然段并以 950-1030 字为目标；每段承载一组连续论证，不要把每句话或每个观点拆成单独段落。
- 每集情报价值点必须为 350-500 个中文字符（忽略空白），本次请写成恰好 2 个自然段并以 470-490 字为目标，避免再次低于下限。两段之间只保留一个空行，不要把每句话拆成单独段落。
- 保留重要案例、数字、因果机制、分歧、限制条件和可验证指标；删去重复铺陈与同义反复，不得用空话凑字数。
- 不得改写或推断本输入之外的事实。输出前逐集计算两部分字数，超出范围时先自行调整再回答。

待压缩内容：

{joined}
"""


def _parse_compacted_episode_prose(text: str) -> dict[int, tuple[str, str]]:
    text = _strip_code_fences(text)
    matches = list(re.finditer(r"^###\s+情报\s+(\d+)\s*$", text, re.MULTILINE))
    parsed: dict[int, tuple[str, str]] = {}
    for position, match in enumerate(matches):
        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        block = text[match.end() : end]
        summary = re.search(
            r"^-\s*核心内容摘要[：:]\s*(.*?)(?=^-\s*情报价值点[：:])",
            block,
            re.DOTALL | re.MULTILINE,
        )
        value = re.search(
            r"^-\s*情报价值点[：:]\s*(.*?)\s*\Z",
            block,
            re.DOTALL | re.MULTILINE,
        )
        if summary and value:
            cleaned_value = re.sub(r"(?:\n\s*---\s*)+\Z", "", value.group(1)).strip()
            parsed[int(match.group(1))] = (summary.group(1).strip(), cleaned_value)
    return parsed


def _format_compacted_episode_prose(items: dict[int, tuple[str, str]]) -> str:
    return "\n\n---\n\n".join(
        f"### 情报 {index}\n\n- 核心内容摘要：\n{summary}\n\n- 情报价值点：\n{value}"
        for index, (summary, value) in sorted(items.items())
    ) + "\n"


def _episode_prose_issues(
    expected: set[int], parsed: dict[int, tuple[str, str]]
) -> tuple[list[str], set[int]]:
    issues: list[str] = []
    failed: set[int] = set(expected - set(parsed))
    for index in sorted(expected & set(parsed)):
        summary, value = parsed[index]
        summary_length = len(re.sub(r"\s+", "", summary))
        value_length = len(re.sub(r"\s+", "", value))
        summary_paragraphs = len([part for part in re.split(r"\n\s*\n", summary) if part.strip()])
        value_paragraphs = len([part for part in re.split(r"\n\s*\n", value) if part.strip()])
        if not 800 <= summary_length <= 1150 or not 3 <= summary_paragraphs <= 4:
            failed.add(index)
            issues.append(
                f"情报 {index} 摘要 {summary_length} 字/{summary_paragraphs} 段，目标 850-1050 字，容差 800-1150 字/3-4 段"
            )
        if not 320 <= value_length <= 550 or not 2 <= value_paragraphs <= 3:
            failed.add(index)
            issues.append(
                f"情报 {index} 价值点 {value_length} 字/{value_paragraphs} 段，目标 350-500 字，容差 320-550 字/2-3 段"
            )
    for index in sorted(expected - set(parsed)):
        issues.append(f"缺少情报 {index}")
    return issues, failed


def _summary_valid(text: str) -> bool:
    length = len(re.sub(r"\s+", "", text))
    paragraphs = len([part for part in re.split(r"\n\s*\n", text) if part.strip()])
    return 800 <= length <= 1150 and 3 <= paragraphs <= 4


def _value_valid(text: str) -> bool:
    length = len(re.sub(r"\s+", "", text))
    paragraphs = len([part for part in re.split(r"\n\s*\n", text) if part.strip()])
    return 320 <= length <= 550 and 2 <= paragraphs <= 3


def _merge_episode_prose(
    existing: dict[int, tuple[str, str]], incoming: dict[int, tuple[str, str]]
) -> dict[int, tuple[str, str]]:
    merged = dict(existing)
    for index, (new_summary, new_value) in incoming.items():
        old_summary, old_value = merged.get(index, ("", ""))
        summary = new_summary if _summary_valid(new_summary) or not _summary_valid(old_summary) else old_summary
        value = new_value if _value_valid(new_value) or not _value_valid(old_value) else old_value
        merged[index] = (summary, value)
    return merged


def _replace_episode_prose(text: str, replacements: dict[int, tuple[str, str]]) -> str:
    def replace_episode(match: re.Match[str]) -> str:
        index = int(match.group(1))
        block = match.group(0)
        if index not in replacements:
            return block
        summary, value = replacements[index]
        block = SUMMARY_BLOCK_RE.sub(lambda item: item.group(1) + summary + "\n", block, count=1)
        block = VALUE_BLOCK_RE.sub(lambda item: item.group(1) + value + "\n", block, count=1)
        return block

    return EPISODE_BLOCK_RE.sub(replace_episode, text)


def _lock_non_prose(text: str) -> str:
    text = SUMMARY_BLOCK_RE.sub(lambda item: item.group(1) + "<LOCKED_SUMMARY>\n", text)
    return VALUE_BLOCK_RE.sub(lambda item: item.group(1) + "<LOCKED_VALUE>\n", text)


def compact_episode_prose(package_dir: Path, *, model: str, timeout: int, resume: bool = False) -> Path:
    evidence = _read_json(package_dir / "transcript-evidence-full.json")
    run_id = evidence["run_id"]
    report_path = ROOT / "reports" / "markdown" / f"{run_id}-gemini-report.md"
    report = report_path.read_text(encoding="utf-8")
    current: dict[int, tuple[str, str]] = {}
    for match in EPISODE_BLOCK_RE.finditer(report):
        summary = SUMMARY_BLOCK_RE.search(match.group(0))
        value = VALUE_BLOCK_RE.search(match.group(0))
        if not summary or not value:
            raise SystemExit(f"情报 {match.group(1)} 缺少摘要或价值点。")
        current[int(match.group(1))] = (summary.group(2).strip(), value.group(2).strip())
    expected = {int(episode["index"]) for episode in evidence["episodes"]}
    if set(current) != expected:
        raise SystemExit(f"研报情报编号与 evidence 不一致：{sorted(set(current) ^ expected)}")

    chunk_dir = ROOT / "data" / "gemini_chunks" / run_id
    response_path = chunk_dir / "episode-prose-compacted-latest.md"
    if resume and response_path.exists():
        response = response_path.read_text(encoding="utf-8")
    else:
        response = _generate_text(
            _episode_prose_prompt(current),
            model=model,
            max_output_tokens=24576,
            temperature=0.1,
            timeout=timeout,
        )
        response_path.write_text(response, encoding="utf-8")
    replacements = _parse_compacted_episode_prose(response)
    retry_path = chunk_dir / "episode-prose-compacted-retry.md"
    state_path = chunk_dir / "episode-prose-compacted-state.md"
    if resume and retry_path.exists():
        replacements = _merge_episode_prose(
            replacements,
            _parse_compacted_episode_prose(retry_path.read_text(encoding="utf-8")),
        )
    if resume and state_path.exists():
        replacements = _merge_episode_prose(
            replacements,
            _parse_compacted_episode_prose(state_path.read_text(encoding="utf-8")),
        )
    state_path.write_text(_format_compacted_episode_prose(replacements), encoding="utf-8")
    issues, failed = _episode_prose_issues(expected, replacements)
    if failed:
        retry_input = {index: current[index] for index in sorted(failed)}
        retry = _generate_text(
            _episode_prose_prompt(retry_input)
            + "\n\n上一版未通过项：\n- "
            + "\n- ".join(issues),
            model=model,
            max_output_tokens=12288,
            temperature=0.1,
            timeout=timeout,
        )
        retry_path.write_text(retry, encoding="utf-8")
        replacements = _merge_episode_prose(replacements, _parse_compacted_episode_prose(retry))
        state_path.write_text(_format_compacted_episode_prose(replacements), encoding="utf-8")
        issues, failed = _episode_prose_issues(expected, replacements)
    if issues:
        raise SystemExit("逐集压缩未通过硬性字数门槛：" + "；".join(issues))

    updated_report = _replace_episode_prose(report, replacements)
    if _lock_non_prose(updated_report) != _lock_non_prose(report):
        raise SystemExit("压缩操作触及了摘要/价值点之外的锁定内容。")

    brief_updates: dict[Path, str] = {}
    for index, replacement in replacements.items():
        brief_path = chunk_dir / f"{index:02d}-episode-brief.md"
        original = brief_path.read_text(encoding="utf-8")
        updated = _replace_episode_prose(original, {index: replacement})
        if _lock_non_prose(updated) != _lock_non_prose(original):
            raise SystemExit(f"情报 {index} brief 的锁定内容发生变化。")
        brief_updates[brief_path] = updated

    report_path.write_text(updated_report, encoding="utf-8")
    for brief_path, updated in brief_updates.items():
        brief_path.write_text(updated, encoding="utf-8")
    print(report_path)
    return report_path


def compact_existing_report(package_dir: Path, *, model: str, timeout: int) -> Path:
    evidence = _read_json(package_dir / "transcript-evidence-full.json")
    run_id = evidence["run_id"]
    report_path = ROOT / "reports" / "markdown" / f"{run_id}-gemini-report.md"
    report = report_path.read_text(encoding="utf-8")
    title = re.search(r"^#\s+.+$", report, re.MULTILINE)
    first = re.search(r"^## 第一部分.*?(?=^## 第二部分)", report, re.DOTALL | re.MULTILINE)
    second = re.search(r"^## 第二部分.*?(?=^## 第三部分)", report, re.DOTALL | re.MULTILINE)
    integrated = re.search(r"^## 第三部分.*\Z", report, re.DOTALL | re.MULTILINE)
    if not all([title, first, second, integrated]):
        raise SystemExit("Existing report is missing the expected five-part structure.")
    prompt = f"""你是播客情报研报主编。请压缩下面已经由 Gemini 生成并通过事实核查的综合内容，不得增加、删除或改变事实、数字、节目归属、观点边界和反证条件。

只输出 Markdown 一级标题以及第一、三、四、五部分。保留当前建设性双语主标题。严格控制篇幅：第一部分600-800汉字，第三部分1600-2000汉字，第四部分1000-1400汉字，第五部分1200-1600汉字；任何一部分都不得超过上限。第一部分最多三个紧凑段落，不得重复第三至第五部分的展开论证。保留跨节目综合分析、关键机制、边界条件、反证和可测行动；删除重复铺陈，不得改成逐集摘要。五大部分标题使用 `##`；内部主题只能是独立的 `**加粗小标题**`，不得使用额外 H2/H3、斜体、Run ID、Report Date、Word Count或“第X部分完”。输出前逐部分计算字数，超过上限时先继续压缩再回答。

现有综合内容：

{title.group(0)}

{first.group(0).strip()}

{integrated.group(0).strip()}
"""
    compacted = _generate_text(
        prompt,
        model=model,
        max_output_tokens=8192,
        temperature=0.1,
        timeout=timeout,
    )
    parts = _split_synthesis(compacted)
    issues = _synthesis_issues(parts)
    if issues:
        raise SystemExit("Compacted synthesis failed quality gates: " + "; ".join(issues))
    new_title, new_first, third, fourth, fifth = parts
    maximums = {
        "第一部分": (new_first, 1100),
        "第三部分": (third, 2200),
        "第四部分": (fourth, 1600),
        "第五部分": (fifth, 1800),
    }
    too_long = [f"{label} {len(section)} 字（上限 {maximum}）" for label, (section, maximum) in maximums.items() if len(section) > maximum]
    if too_long:
        raise SystemExit("Compacted synthesis still exceeds the accepted report scale: " + "; ".join(too_long))
    extra_h2 = [
        heading for heading in re.findall(r"^##\s+(.+)$", compacted, re.MULTILINE)
        if not any(heading.startswith(part) for part in ["第一部分", "第三部分", "第四部分", "第五部分"])
    ]
    if extra_h2:
        raise SystemExit(f"Compacted synthesis contains extra H2 headings: {extra_h2}")
    body = "\n\n".join([
        new_title,
        new_first,
        second.group(0).strip(),
        "<!-- pagebreak -->",
        third,
        fourth,
        fifth,
    ]) + "\n"
    report_path.write_text(body, encoding="utf-8")
    print(report_path)
    return report_path


def assemble(package_dir: Path, *, model: str, timeout: int, synthesis_file: Path | None = None) -> Path:
    evidence = _read_json(package_dir / "transcript-evidence-full.json")
    manifest = _read_json(package_dir / "episode-manifest.json")
    run_id = evidence["run_id"]
    chunk_dir = ROOT / "data" / "gemini_chunks" / run_id
    briefs = []
    for episode in evidence["episodes"]:
        brief_path = chunk_dir / f"{int(episode['index']):02d}-episode-brief.md"
        if not brief_path.exists():
            raise SystemExit(f"Missing episode brief: {brief_path}")
        brief = _normalize_brief(brief_path.read_text(encoding="utf-8").strip(), episode)
        briefs.append(brief)

    report_window = evidence.get("report_window") or manifest.get("report_window") or {}
    report_date = evidence.get("report_date") or manifest.get("report_date") or ""
    compact_briefs = [_compact_brief(brief) for brief in briefs]
    if synthesis_file:
        synthesis = synthesis_file.read_text(encoding="utf-8")
        parts = _split_synthesis(synthesis)
        issues = _synthesis_issues(parts)
        if issues:
            parts = _repair_synthesis_parts(
                parts,
                issues,
                run_id=run_id,
                report_date=report_date,
                report_window=report_window,
                compact_briefs=compact_briefs,
                chunk_dir=chunk_dir,
                model=model,
                timeout=timeout,
            )
            issues = _synthesis_issues(parts)
    else:
        synthesis = _generate_text(
            _synthesis_prompt(run_id, report_date, report_window, compact_briefs),
            model=model,
            max_output_tokens=12288,
            temperature=0.2,
            timeout=timeout,
        )
        (chunk_dir / "synthesis-combined-latest.md").write_text(synthesis, encoding="utf-8")
        parts = _split_synthesis(synthesis)
        issues = _synthesis_issues(parts)
        if issues:
            parts = _repair_synthesis_parts(
                parts,
                issues,
                run_id=run_id,
                report_date=report_date,
                report_window=report_window,
                compact_briefs=compact_briefs,
                chunk_dir=chunk_dir,
                model=model,
                timeout=timeout,
            )
            issues = _synthesis_issues(parts)
    if issues:
        raise SystemExit("Synthesis failed quality gates: " + "; ".join(issues))
    title, first, third, fourth, fifth = parts
    third, fourth, fifth = (
        re.sub(r"(?m)^###\s+(.+?)\s*$", r"**\1**", part)
        for part in (third, fourth, fifth)
    )

    final_path = ROOT / "reports" / "markdown" / f"{run_id}-gemini-report.md"
    final_path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n\n".join(
        [
            title,
            first,
            "## 第二部分：情报详情 (Intelligence Details)",
            "\n\n---\n\n".join(briefs),
            third,
            fourth,
            fifth,
        ]
    )
    header = [
        f"<!-- generated_at: {datetime.now().astimezone().isoformat()} -->",
        f"<!-- gemini_model: {model} -->",
        f"<!-- source_package: {package_dir.resolve()} -->",
        f"<!-- chunk_dir: {chunk_dir} -->",
        f"<!-- assembly_mode: {'editorial-synthesis-plus-briefs' if synthesis_file else 'synthesis-plus-briefs'} -->",
        "",
    ]
    final_path.write_text("\n".join(header) + body.strip() + "\n", encoding="utf-8")
    print(final_path)
    return final_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble a Gemini report from completed episode briefs.")
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--model", default="gemini-2.5-flash")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--synthesis-file", type=Path)
    parser.add_argument("--title-only", action="store_true", help="Rewrite only the existing report title with Gemini.")
    parser.add_argument("--title-note", help="Additional constraint for a --title-only correction.")
    parser.add_argument("--compact-existing", action="store_true", help="Ask Gemini to compact only the existing integrated sections.")
    parser.add_argument(
        "--compact-episode-prose",
        action="store_true",
        help="Ask Gemini to compact only episode summaries and value sections to the locked ranges.",
    )
    parser.add_argument(
        "--resume-episode-compaction",
        action="store_true",
        help="Reuse the saved batch response and ask Gemini only for episode prose that failed the locked ranges.",
    )
    args = parser.parse_args()
    if args.title_note and not args.title_only:
        parser.error("--title-note requires --title-only")
    if args.compact_episode_prose:
        compact_episode_prose(
            args.package_dir,
            model=args.model,
            timeout=args.timeout,
            resume=args.resume_episode_compaction,
        )
    elif args.compact_existing:
        compact_existing_report(args.package_dir, model=args.model, timeout=args.timeout)
    elif args.title_only:
        rewrite_title_only(args.package_dir, model=args.model, timeout=args.timeout, title_note=args.title_note)
    else:
        assemble(args.package_dir, model=args.model, timeout=args.timeout, synthesis_file=args.synthesis_file)


if __name__ == "__main__":
    main()

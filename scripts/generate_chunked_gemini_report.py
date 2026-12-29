#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from env_utils import gemini_api_key


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "gemini-2.5-flash"
API_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiQuotaError(RuntimeError):
    pass


def _minute_retry_delay(body: str) -> float | None:
    try:
        details = json.loads(body).get("error", {}).get("details", [])
        minute_limit = any(
            "PerMinute" in str(violation.get("quotaId") or "")
            for detail in details
            for violation in detail.get("violations", [])
        )
        if not minute_limit:
            return None
        for detail in details:
            match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)s", str(detail.get("retryDelay") or ""))
            if match:
                return min(60.0, float(match.group(1)) + 2.0)
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _api_key() -> str:
    return gemini_api_key()


def _generate_text(
    prompt: str,
    *,
    model: str,
    max_output_tokens: int,
    temperature: float,
    timeout: int,
    max_retries: int = 3,
) -> str:
    endpoint = API_ENDPOINT.format(model=urllib.parse.quote(model, safe=""))
    url = f"{endpoint}?key={urllib.parse.quote(_api_key())}"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                response_body = response.read().decode("utf-8")
            break
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 429:
                delay = _minute_retry_delay(body)
                if delay is not None and attempt < max_retries:
                    time.sleep(delay)
                    continue
                raise GeminiQuotaError(f"Gemini API quota exhausted: {body}") from exc
            if (
                exc.code == 400
                and "User location is not supported for the API use" in body
                and attempt < max_retries
            ):
                time.sleep(30 * (attempt + 1))
                continue
            if exc.code in {500, 502, 503, 504} and attempt < max_retries:
                time.sleep(45 * (attempt + 1))
                continue
            raise RuntimeError(f"Gemini API error {exc.code}: {body}") from exc
        except (TimeoutError, socket.timeout, urllib.error.URLError, ConnectionError) as exc:
            if attempt < max_retries:
                time.sleep(30 * (attempt + 1))
                continue
            raise RuntimeError(f"Gemini API network error after retries: {exc}") from exc
    else:
        raise RuntimeError("Gemini API request failed after retries.")

    data = json.loads(response_body)
    chunks: list[str] = []
    for candidate in data.get("candidates", []):
        content = candidate.get("content") or {}
        for part in content.get("parts", []):
            text = part.get("text")
            if text:
                chunks.append(str(text))
    if not chunks:
        raise RuntimeError(f"Gemini response did not contain text: {json.dumps(data, ensure_ascii=False)[:1000]}")
    return "\n\n".join(chunks).strip()


def _episode_prompt(run_id: str, episode: dict[str, Any]) -> str:
    transcript = episode.get("transcript") or {}
    transcript_text = transcript.get("plain_text") or "TRANSCRIPT MISSING"
    manifest = {
        "run_id": run_id,
        "index": episode["index"],
        "podcast_title": episode["podcast_title"],
        "episode_title": episode["episode_title"],
        "published_at": episode["published_at"],
        "rss_episode_url": episode.get("rss_episode_url"),
        "spotify_episode_url": episode.get("spotify_episode_url"),
        "description_preview": episode.get("description_preview"),
        "transcript_source": transcript.get("source"),
        "transcript_language": transcript.get("transcript_language"),
    }
    return f"""你是播客情报分析员。请只基于本 episode 的 transcript 和 manifest 生成结构化中文 brief，不要引用其他 episode，不要根据标题脑补。

输出必须使用 Markdown，并严格包含：

逐字引语只取 transcript 的发言正文，不能把 Speaker 标签、章节名称或小标题并入原句，也不能跨过他人的发言拼成连续引语。金句和证据的译文必须是对应原句的直接翻译，不要用“这句话说明/强调/揭示”替代翻译。所有译文写成闭合的 `*译文*`，不得写成 Markdown 星号列表或双重星号。不要输出连续重复词或异常长行。

凡涉及间谍、犯罪、政治动机、高管离职原因、巨额交易、市场操纵或其他无法仅凭 transcript 独立核验的争议性叙述，必须明确归因为“节目声称”、“嘉宾主张”或“受访者推测”，并指出未经独立核验。不得在情报标题、摘要、价值点或结论中将其写成已证实事实。只有 transcript 中明确给出的身份和职位才能使用，不得根据节目标题补全人物背景。

#### 情报 {episode['index']}：[自拟情报标题]

- 原始标题：{episode['episode_title']}
- 来源与发布者：Spotify | {episode['podcast_title']} | 核心主讲人及职位；如 transcript 中无法确认，写“未在 transcript 中明确”
- 原始链接：{episode.get('spotify_episode_url') or episode.get('rss_episode_url') or episode.get('audio_url') or 'unknown'}
- Transcript 来源：{transcript.get('source') or 'unknown'}
- 核心内容摘要：固定写 3-4 个完整自然段，每段承载一组连续论证，不要把每个观点拆成小段。四段时每段约 220-250 个非空白中文字符，最终会由本地检查器按非空白字符强制验收为 850-1050 字。必须只基于 transcript，覆盖节目问题与背景、主要论点链条、至少两个具体案例/数字/行动、背后的因果机制、重要分歧或限制条件、最终结论。不要把证据锚点原句简单重复成摘要，不要用空泛形容词凑字数。若 transcript 很长，必须综合其主要阶段而不是只总结开头。
- 情报价值点：固定写 2 个自然段，每段约 190-230 个非空白中文字符。最终会由本地检查器按非空白字符强制验收为 350-500 字。分别说明对企业/产品/投资或组织决策的意义、适用边界和可验证指标；不能只给一句泛泛建议。两段之间必须保留一个完整空行，不能连成同一个 Markdown 段落。
- 关键金句 / 结论：通常 2 条、最多 3 条有实质意义且可逐字核验的来源原句；每条原句下一行都要有无标签斜体译文。英文原句译成中文，中文原句译成英文；原句保持正体。译文不能写成“这句话说明……”之类的解释。不要写 `中文解释：`、`中文翻译：`、`中文翻译/解释：`、`英文解释：`、`英文翻译：`、`英文翻译/解释：` 等标签。必须先通读原文寻找可核验金句，确实没有时才写成 `转述结论`，不要伪装成直接引语；不要在这一部分写 timestamp、Speaker 1、发言者 1 等证据标记，时间戳只放在证据锚点。
- 证据锚点：至少 3 个 timestamp + 可核验的来源原句。英文锚点下一行必须直接写无标签的斜体中文翻译，例如 `*这是对应的中文翻译。*`；中文原生锚点不重复翻译。证据必须有信息价值，能支撑具体观点、机制、数字、例子、分歧或战略判断。不要使用寒暄、感谢、广告、片头片尾、泛泛介绍、互相称赞或结束语作为证据锚点。

每集证据优先选 3-6 条，绝不超过 8 条。统一格式为 `  - [m:ss] 来源原句`，紧接下一行 `    *中文译文*`。原句前不得保留 `Speaker 1:`、`Speaker 2:`、“发言者”等转录标签。每条只保留一至两句有信息价值的原句，不要整段对话、多个时间戳或来回短答。中文来源只保留原句，不增加中文解释作为“翻译”。

Manifest JSON:
```json
{json.dumps(manifest, ensure_ascii=False, indent=2)}
```

Transcript:
```text
{transcript_text}
```
"""


def _section(brief: str, label: str, next_label: str) -> str:
    match = re.search(rf"- {re.escape(label)}[：:]\s*(.*?)(?=\n- {re.escape(next_label)}[：:])", brief, re.S)
    return match.group(1).strip() if match else ""


def _normalize_brief_layout(brief: str) -> str:
    brief = re.sub(
        r"(?m)^([ \t]*(?:-[ \t]*)?)关键金\s*/\s*结论[：:]",
        r"\1关键金句 / 结论：",
        brief,
    )
    labels = (
        "原始标题", "来源与发布者", "原始链接", "Transcript 来源", "核心内容摘要",
        "情报价值点", "关键金句 / 结论", "证据锚点",
    )
    pattern = re.compile(rf"^[ \t]*(?:-[ \t]*)?({'|'.join(re.escape(label) for label in labels)})([：:])", re.M)
    brief = pattern.sub(lambda match: f"- {match.group(1)}{match.group(2)}", brief)
    return re.sub(r"(?<=[\u4e00-\u9fff])\n\s*\n(?=[\u4e00-\u9fff])", "", brief)


def _standalone_field(markdown: str, label: str) -> str:
    markdown = re.sub(r"(?m)^([ \t]*(?:-[ \t]*)?)核心内容\s*\n\s*摘要([：:])", r"\1核心内容摘要\2", markdown)
    field_names = (
        "原始标题", "来源与发布者", "原始链接", "Transcript 来源", "核心内容摘要",
        "情报价值点", "关键金句 / 结论", "证据锚点",
    )
    next_field = "|".join(re.escape(name) for name in field_names)
    match = re.search(
        rf"^[ \t]*(?:-[ \t]*)?(?:\*\*)?{re.escape(label)}[：:](?:\*\*)?\s*(.*?)(?=^[ \t]*(?:-[ \t]*)?(?:\*\*)?(?:{next_field})[：:]|\Z)",
        markdown,
        re.M | re.S,
    )
    if match:
        return match.group(1).strip()
    heading = re.match(r"^[ \t]*(?:-[ \t]*)?(?:\*\*)?([^\n：:]{1,30})[：:](?:\*\*)?\s*", markdown)
    if heading and re.sub(r"(?<=[\u4e00-\u9fff])[A-Za-z](?=[\u4e00-\u9fff])", "", heading.group(1)) == label:
        return markdown[heading.end():].strip()
    return ""


def _replace_section(brief: str, label: str, next_label: str, content: str) -> str:
    pattern = re.compile(
        rf"(- {re.escape(label)}[：:]\s*)(.*?)(?=\n- {re.escape(next_label)}[：:])",
        re.S,
    )
    updated, count = pattern.subn(lambda match: match.group(1) + content.strip(), brief, count=1)
    if count != 1:
        raise ValueError(f"Could not replace {label} in Gemini brief")
    return updated


def _reflow_prose_paragraphs(brief: str) -> str:
    for label, next_label, lower, upper, minimum, maximum, preferred in (
        ("核心内容摘要", "情报价值点", 800, 1150, 3, 4, 4),
        ("情报价值点", "关键金句 / 结论", 320, 550, 2, 3, 2),
    ):
        content = _section(brief, label, next_label)
        if not lower <= len(re.sub(r"\s+", "", content)) <= upper:
            continue
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", content) if part.strip()]
        if len(paragraphs) > maximum:
            while len(paragraphs) > maximum:
                pair = min(
                    range(len(paragraphs) - 1),
                    key=lambda index: len(paragraphs[index]) + len(paragraphs[index + 1]),
                )
                separator = " " if re.search(r"[A-Za-z0-9]$", paragraphs[pair]) else ""
                paragraphs[pair:pair + 2] = [paragraphs[pair] + separator + paragraphs[pair + 1]]
            brief = _replace_section(brief, label, next_label, "\n\n".join(paragraphs))
            continue
        if 1 < len(paragraphs) < minimum:
            longest = max(range(len(paragraphs)), key=lambda index: len(paragraphs[index]))
            sentences = [part for part in re.split(r"(?<=[。！？])(?=\S)", paragraphs[longest]) if part]
            if len(sentences) >= 2:
                midpoint = min(
                    range(1, len(sentences)),
                    key=lambda index: abs(sum(len(part) for part in sentences[:index]) - len(paragraphs[longest]) / 2),
                )
                paragraphs[longest:longest + 1] = [
                    "".join(sentences[:midpoint]).strip(),
                    "".join(sentences[midpoint:]).strip(),
                ]
                brief = _replace_section(brief, label, next_label, "\n\n".join(paragraphs))
            continue
        if len(paragraphs) != 1:
            continue
        sentences = [part for part in re.split(r"(?<=[。！？])(?=\S)", "".join(paragraphs)) if part]
        count = min(preferred, len(sentences))
        if count < minimum:
            continue
        total = sum(len(part) for part in sentences)
        pieces: list[str] = []
        start = 0
        for group in range(1, count):
            candidates = range(start + 1, len(sentences) - (count - group) + 1)
            end = min(candidates, key=lambda index: abs(sum(len(part) for part in sentences[:index]) - total * group / count))
            pieces.append("".join(sentences[start:end]).strip())
            start = end
        pieces.append("".join(sentences[start:]).strip())
        brief = _replace_section(brief, label, next_label, "\n\n".join(pieces))
    return brief


def _brief_issues(brief: str) -> list[str]:
    issues: list[str] = []
    summary = _section(brief, "核心内容摘要", "情报价值点")
    value = _section(brief, "情报价值点", "关键金句 / 结论")
    summary_paragraphs = [part for part in re.split(r"\n\s*\n", summary) if part.strip()]
    value_paragraphs = [part for part in re.split(r"\n\s*\n", value) if part.strip()]
    summary_length = len(re.sub(r"\s+", "", summary))
    value_length = len(re.sub(r"\s+", "", value))
    if not 800 <= summary_length <= 1150 or not 3 <= len(summary_paragraphs) <= 4:
        issues.append(
            f"核心内容摘要当前 {summary_length} 字、{len(summary_paragraphs)} 段，目标 850-1050 字，容差 800-1150 字，且必须 3-4 段"
        )
    if not 320 <= value_length <= 550 or not 2 <= len(value_paragraphs) <= 3:
        issues.append(
            f"情报价值点当前 {value_length} 字、{len(value_paragraphs)} 段，目标 350-500 字，容差 320-550 字，且必须 2-3 段"
        )
    anchor_block = brief.split("- 证据锚点：", 1)[-1] if "- 证据锚点：" in brief else ""
    anchors = re.findall(r"^\s*- \[[^\]]+\]\s+(.+)$", anchor_block, re.M)
    if not 3 <= len(anchors) <= 8:
        issues.append(f"证据锚点当前 {len(anchors)} 条，必须 3-8 条")
    for anchor in anchors:
        words = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]", anchor)
        if len(words) < 7:
            issues.append(f"证据锚点过短且缺乏独立信息：{anchor[:80]}")
        if re.match(r"(?:Speaker\s*\d+|发言者\s*\d*)[：:]", anchor, re.IGNORECASE):
            issues.append(f"证据锚点残留发言者标签：{anchor[:80]}")
    return issues


def _drop_low_value_anchors(brief: str) -> str:
    if "- 证据锚点：" not in brief:
        return brief
    head, anchor_block = brief.split("- 证据锚点：", 1)
    lines = anchor_block.splitlines()
    keep: list[str] = []
    index = 0
    kept_anchors = 0
    while index < len(lines):
        match = re.match(r"^(\s*- \[[^\]]+\]\s+)(.+)$", lines[index])
        if match:
            words = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]", match.group(2))
            if len(words) < 7 or kept_anchors >= 8:
                index += 1
                if index < len(lines) and re.match(r"^\s+\*.+\*\s*$", lines[index]):
                    index += 1
                continue
            kept_anchors += 1
        keep.append(lines[index])
        index += 1
    return head + "- 证据锚点：" + "\n".join(keep)


def _final_prompt(run_id: str, episode_briefs: list[str]) -> str:
    joined = "\n\n---\n\n".join(episode_briefs)
    episode_count = len(episode_briefs)
    return f"""请基于以下 {episode_count} 个已经按 manifest 顺序生成的 episode brief，生成最终中文播客情报研报。

要求：
- 必须先输出一个一级标题 `# ...`。标题必须建设性、观点明确，让读者一眼抓住本期研报的核心主题；标题必须包含英文翻译，格式如 `# 中文标题 (English Title)`。不要使用日期、run id、窗口信息或泛泛的“Spotify 播客情报研报”作为主标题。
- 不要新增 brief 之外的 episode。
- 第二部分必须且只能包含情报 1 到情报 {episode_count}。
- 第二部分必须逐字保留每个 brief 的 `#### 情报 N` 结构、原始标题、原始链接、Transcript 来源、关键金句和证据锚点。
- 可以润色每个 brief 的中文表达，但不得删除任何 episode，不得改变顺序。
- 情报 1 的 `关键金句 / 结论` 必须和其他 episode 同质量：如果源 transcript 为英文，至少保留 1 条英文原句或高度接近原文，并在下一行直接写斜体中文翻译/解释；不要只留下转述结论，不要写 `中文解释：`、`中文翻译：`、`中文翻译/解释：`、`英文解释：`、`英文翻译：`、`英文翻译/解释：` 等标签。
- 证据锚点必须有信息价值。英文锚点下一行逐条保留无标签的斜体中文翻译；中文原生锚点不重复翻译。删除寒暄、感谢、广告、片头片尾、泛泛介绍、互相称赞或结束语等低价值锚点。
- 第一部分写约 700 字摘要。
- 第三部分做真正的跨节目专题分析：抽出贯穿多集的结构性主题，不要按 episode 逐个总结。
- 第四部分写第二层思维：必须提出跨节目抽象判断和背后机制，不要复述单集内容。
- 第五部分写结论与战略意义：必须形成统一战略判断，不要写成泛泛建议清单。
- 输出 Markdown。

必须输出五个二级标题：`## 第一部分：本期核心判断 (Core Judgment)`、`## 第二部分：逐集情报与证据 (Episode Intelligence and Evidence)`、`## 第三部分：跨节目专题分析 (Cross-Episode Thematic Analysis)`、`## 第四部分：第二层思维 (Second-Order Thinking)`、`## 第五部分：结论与战略意义 (Conclusion and Strategic Implications)`。
第三、四、五部分每部分至少展开三个主题，每个主题用两段以上解释机制、证据关联与约束；第五部分额外明确行动顺序和可衡量的验证指标。小标题和重点判断用加粗，不得斜体。只分析本期 brief 中的内容，区分受访者主张、个案和研报推论，不把争议叙述写成已验证事实。

Run ID: {run_id}

Episode briefs:

{joined}
"""


def generate_chunked(
    package_dir: Path,
    *,
    model: str,
    sleep_seconds: int,
    resume: bool,
    timeout: int,
    briefs_only: bool = False,
    only_index: int | None = None,
    start_index: int | None = None,
    failed_only: bool = False,
    editorial_note: str | None = None,
) -> Path:
    evidence_path = package_dir / "transcript-evidence-full.json"
    evidence = _read_json(evidence_path)
    run_id = evidence["run_id"]
    chunk_dir = ROOT / "data" / "gemini_chunks" / run_id
    chunk_dir.mkdir(parents=True, exist_ok=True)

    briefs: list[str] = []
    episodes = evidence["episodes"]
    if only_index is not None:
        episodes = [episode for episode in episodes if int(episode["index"]) == only_index]
        if not episodes:
            raise SystemExit(f"Episode index {only_index} does not exist in {evidence_path}.")
    elif start_index is not None:
        episodes = [episode for episode in episodes if int(episode["index"]) >= start_index]
        if not episodes:
            raise SystemExit(f"No episodes at or after index {start_index} exist in {evidence_path}.")
    if failed_only:
        episodes = [
            episode
            for episode in episodes
            if not (chunk_dir / f"{int(episode['index']):02d}-episode-brief.md").exists()
            or _brief_issues(
                (chunk_dir / f"{int(episode['index']):02d}-episode-brief.md").read_text(encoding="utf-8")
            )
        ]
        if not episodes:
            print(f"all episode briefs already pass quality gates: {chunk_dir}")
            return chunk_dir
    for offset, episode in enumerate(episodes):
        index = int(episode["index"])
        brief_path = chunk_dir / f"{index:02d}-episode-brief.md"
        meta_path = chunk_dir / f"{index:02d}-episode-brief.json"
        work_path = chunk_dir / f"{index:02d}-episode-brief.work.md"
        diagnostic_path = chunk_dir / f"{index:02d}-targeted-reply.unparsed.md"
        if resume and brief_path.exists():
            brief = _normalize_brief_layout(brief_path.read_text(encoding="utf-8"))
            print(f"resume {index}/{len(episodes)} {brief_path}")
        else:
            print(f"generate {index}/{len(episodes)} {episode['episode_title']}")
            try:
                base_prompt = _episode_prompt(run_id, episode)
                if editorial_note:
                    base_prompt += "\n\n本次定向事实边界修订：\n" + editorial_note + "\n"
                if resume and work_path.exists():
                    brief = _reflow_prose_paragraphs(_normalize_brief_layout(work_path.read_text(encoding="utf-8")))
                    issues = _brief_issues(brief)
                    print(f"resume targeted repair {index}: {'; '.join(issues)}")
                    if diagnostic_path.exists():
                        labels = [label for label in ("核心内容摘要", "情报价值点") if any(issue.startswith(label) for issue in issues)]
                        if len(labels) == 1:
                            label = labels[0]
                            replacement = _standalone_field(diagnostic_path.read_text(encoding="utf-8"), label)
                            if replacement:
                                next_label = "情报价值点" if label == "核心内容摘要" else "关键金句 / 结论"
                                candidate = _reflow_prose_paragraphs(_replace_section(brief, label, next_label, replacement))
                                if not _brief_issues(candidate):
                                    brief, issues = candidate, []
                else:
                    brief = ""
                    issues = []
                for quality_attempt in range(4):
                    if brief and not issues:
                        break
                    quality_prompt = base_prompt
                    prose_fields = [
                        label
                        for label in ("核心内容摘要", "情报价值点")
                        if any(issue.startswith(label) for issue in issues)
                    ]
                    targeted_prose_retry = bool(issues) and len(prose_fields) > 0 and all(
                        issue.startswith(("核心内容摘要", "情报价值点")) for issue in issues
                    )
                    if targeted_prose_retry:
                        excerpts = []
                        directions = []
                        needs_source_context = False
                        for label in prose_fields:
                            next_label = "情报价值点" if label == "核心内容摘要" else "关键金句 / 结论"
                            content = _section(brief, label, next_label)
                            excerpts.append(f"- {label}：{content}")
                            length = len(re.sub(r"\s+", "", content))
                            if label == "核心内容摘要":
                                target = "900-1000 字、4 个完整自然段，每段约 230-250 个非空白中文字符"
                                lower, upper = 800, 1150
                            else:
                                target = "380-460 字、2 个完整自然段，每段约 190-230 个非空白中文字符"
                                lower, upper = 320, 550
                            if length < lower:
                                needs_source_context = True
                                directions.append(f"{label}目前 {length} 字，须基于同集事实扩写到 {target}；不要填充或重复。")
                            elif length > upper:
                                directions.append(f"{label}目前 {length} 字，须压缩到 {target}；删除重复措辞，保留关键事实、机制和适用边界，不要扩写。")
                            else:
                                directions.append(f"{label}字数已合格，只调整为 {target.split('、', 1)[1]}，尽量保留原句。")
                        quality_prompt = (
                            "你只修订下面 Gemini 已写出的字段，不要引入无来源的新事实、人物、数字或结论，"
                            "不要改动其他字段。只输出需要修订的字段，每个字段以 `- 字段名：` 开头，不要解释。"
                            "字数按去除空白后的中文字符数计算，输出前逐段自查。\n\n修订方向：\n- "
                            + "\n- ".join(directions) + "\n\n未通过项：\n- "
                            + "\n- ".join(issues) + "\n\n现有字段：\n" + "\n\n".join(excerpts)
                        )
                        if needs_source_context:
                            quality_prompt += (
                                "\n\n同集已生成摘要（仅供事实核对）：\n"
                                + _section(brief, "核心内容摘要", "情报价值点")
                                + "\n\n同集已有证据锚点（仅供事实核对）：\n"
                                + brief.split("- 证据锚点：", 1)[-1][:4000]
                                + "\n\n同集原始 transcript 节选（可据此补充具体事实、机制和例子，不得脑补）：\n"
                                + str((episode.get("transcript") or {}).get("plain_text") or "")[:16000]
                            )
                        if editorial_note:
                            quality_prompt += "\n\n本次定向修订要求：\n" + editorial_note
                    elif issues:
                        quality_prompt += (
                            "\n\n上一版未通过下列硬性质量门槛。请从原 transcript 重新生成完整 brief，"
                            "不要解释修改过程。未通过项：\n- " + "\n- ".join(issues)
                        )
                    response = _generate_text(
                        quality_prompt,
                        model=model,
                        max_output_tokens=12288,
                        temperature=0.2,
                        timeout=timeout,
                    )
                    if targeted_prose_retry:
                        missing_fields = []
                        for label in prose_fields:
                            replacement = _standalone_field(response, label)
                            if not replacement:
                                missing_fields.append(label)
                                continue
                            next_label = "情报价值点" if label == "核心内容摘要" else "关键金句 / 结论"
                            brief = _replace_section(brief, label, next_label, replacement)
                        if missing_fields:
                            diagnostic_path.write_text(response + "\n", encoding="utf-8")
                            raise RuntimeError(
                                f"Episode {index} targeted reply omitted fields {missing_fields}; "
                                f"inspect {diagnostic_path} before retrying"
                            )
                    else:
                        brief = response
                    brief = _reflow_prose_paragraphs(_drop_low_value_anchors(_normalize_brief_layout(brief)))
                    work_path.write_text(brief + "\n", encoding="utf-8")
                    issues = _brief_issues(brief)
                    if not issues:
                        break
                    print(f"quality retry {index}: {'; '.join(issues)}")
                if issues:
                    raise RuntimeError(
                        f"Episode {index} failed brief quality gates after retry: {'; '.join(issues)}"
                    )
            except GeminiQuotaError as exc:
                status_path = chunk_dir / "STATUS.json"
                _write_json(
                    status_path,
                    {
                        "status": "blocked_quota",
                        "blocked_at": datetime.now().astimezone().isoformat(),
                        "model": model,
                        "next_episode_index": index,
                        "completed_episode_count": len(briefs),
                        "error": str(exc)[:2000],
                    },
                )
                print(status_path)
                raise SystemExit(f"Quota exhausted after {len(briefs)} completed episodes. Resume later.") from exc
            brief_path.write_text(brief + "\n", encoding="utf-8")
            work_path.unlink(missing_ok=True)
            diagnostic_path.unlink(missing_ok=True)
            _write_json(
                meta_path,
                {
                    "created_at": datetime.now().astimezone().isoformat(),
                    "model": model,
                    "run_id": run_id,
                    "episode_index": index,
                    "episode_title": episode["episode_title"],
                },
            )
            if offset < len(episodes) - 1 and sleep_seconds > 0:
                time.sleep(sleep_seconds)
        briefs.append(brief)

    if briefs_only:
        _write_json(chunk_dir / "STATUS.json", {
            "status": "briefs_complete_pending_synthesis",
            "updated_at": datetime.now().astimezone().isoformat(),
            "model": model,
            "completed_episode_count": len(briefs),
        })
        print(chunk_dir)
        return chunk_dir

    final_path = ROOT / "reports" / "markdown" / f"{run_id}-gemini-report.md"
    final_path.parent.mkdir(parents=True, exist_ok=True)
    print("generate final report")
    try:
        final_report = _generate_text(
            _final_prompt(run_id, briefs),
            model=model,
            max_output_tokens=65536,
            temperature=0.2,
            timeout=timeout,
        )
    except GeminiQuotaError as exc:
        status_path = chunk_dir / "STATUS.json"
        _write_json(
            status_path,
            {
                "status": "blocked_quota_final_report",
                "blocked_at": datetime.now().astimezone().isoformat(),
                "model": model,
                "completed_episode_count": len(briefs),
                "error": str(exc)[:2000],
            },
        )
        print(status_path)
        raise SystemExit("Quota exhausted before final report. Resume later.") from exc
    header = [
        f"<!-- generated_at: {datetime.now().astimezone().isoformat()} -->",
        f"<!-- gemini_model: {model} -->",
        f"<!-- source_package: {package_dir.resolve()} -->",
        f"<!-- chunk_dir: {chunk_dir} -->",
        "",
    ]
    final_path.write_text("\n".join(header) + final_report + "\n", encoding="utf-8")
    print(final_path)
    return final_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a Gemini report in per-episode chunks.")
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--sleep-seconds", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--briefs-only", action="store_true")
    parser.add_argument("--only-index", type=int, help="Generate only one episode brief by manifest index.")
    parser.add_argument("--editorial-note", help="Additional fact-boundary instruction for a single --only-index retry.")
    parser.add_argument("--start-index", type=int, help="Generate manifest episodes starting at this index.")
    parser.add_argument("--failed-only", action="store_true", help="Generate only missing or quality-failing briefs.")
    args = parser.parse_args()
    if args.editorial_note and args.only_index is None:
        parser.error("--editorial-note requires --only-index")
    generate_chunked(
        args.package_dir,
        model=args.model,
        sleep_seconds=args.sleep_seconds,
        resume=not args.no_resume,
        timeout=args.timeout,
        briefs_only=args.briefs_only,
        only_index=args.only_index,
        start_index=args.start_index,
        failed_only=args.failed_only,
        editorial_note=args.editorial_note,
    )


if __name__ == "__main__":
    main()

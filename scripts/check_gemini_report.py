#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from difflib import SequenceMatcher
import unicodedata
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
TIMESTAMP_RE = re.compile(r"\b(?:\d{1,2}:)?\d{1,2}:\d{2}\b")
SECTION_RE = re.compile(r"^####\s+情报\s*(\d+)[：:](.*)$", re.MULTILINE)
TITLE_RE = re.compile(r"原始标题[：:]\s*(.+)")
LINK_RE = re.compile(r"原始链接[：:]\s*(.+)")
TRANSCRIPT_SOURCE_RE = re.compile(r"Transcript\s*来源[：:]\s*(.+)", re.IGNORECASE)
SUMMARY_BLOCK_RE = re.compile(
    r"^-\s*核心内容摘要[：:]\s*(.*?)(?=^-\s*情报价值点[：:])",
    re.DOTALL | re.MULTILINE,
)
VALUE_BLOCK_RE = re.compile(
    r"^-\s*情报价值点[：:]\s*(.*?)(?=^-\s*关键金句\s*/\s*结论[：:])",
    re.DOTALL | re.MULTILINE,
)
REQUIRED_PARTS = [
    "第一部分",
    "第二部分",
    "第三部分",
    "第四部分",
    "第五部分",
]
QUOTE_CANDIDATE_RE = re.compile(r"[\"“](.{12,240}?)[\"”]")
KEY_QUOTE_BLOCK_RE = re.compile(
    r"关键金句\s*/\s*结论[：:](.*?)(?:\n-\s*证据锚点[：:]|\n证据锚点[：:]|\Z)",
    re.DOTALL,
)
KEY_QUOTE_FORBIDDEN_RE = re.compile(
    r"(?:Timestamp\s*:|\bSpeaker\s*\d+\b|发言者\s*\d+|\[\d{1,2}:\d{2}(?::\d{2})?\]|\(\d{1,2}:\d{2}(?::\d{2})?\)|（\d{1,2}:\d{2}(?::\d{2})?）)",
    re.IGNORECASE,
)
EVIDENCE_LABEL_RE = re.compile(r"^-\s*证据锚点[：:]\s*$")
EVIDENCE_ANCHOR_RE = re.compile(r"^-\s*\[(?:[0-9:]+|原文段落\s+\d+)\]\s*(.+)$")
UNTIMED_ANCHOR_RE = re.compile(r"^\s*-\s*\[原文段落\s+\d+\]", re.MULTILINE)
TIMED_ANCHOR_RE = re.compile(r"^\s*-\s*\[[0-9:]+\]", re.MULTILINE)
ITALIC_CHINESE_RE = re.compile(r"^\s+\*[^*]*[\u4e00-\u9fff][^*]*\*\s*$")
ITALIC_TRANSLATION_RE = re.compile(r"^\s*\*[^*]+\*\s*$")


@dataclass
class Finding:
    severity: str
    message: str


def _latest_manifest() -> Path:
    candidates = sorted((ROOT / "data" / "gemini_inputs").glob("*/episode-manifest.json"))
    if not candidates:
        candidates = sorted((ROOT / "data" / "runs").glob("*-manifest.json"))
    if not candidates:
        raise SystemExit("No manifest found.")
    return candidates[-1]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"[\u2018\u2019\u201c\u201d]", "'", value)
    value = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _extract_sections(report: str) -> list[dict[str, Any]]:
    matches = list(SECTION_RE.finditer(report))
    sections = []
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(report)
        body = report[start:end]
        sections.append(
            {
                "number": int(match.group(1)),
                "heading": match.group(2).strip(),
                "body": body,
                "start_offset": start,
            }
        )
    return sections


def _extract_field(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    if not match:
        return None
    return match.group(1).strip().strip("`")


def _episode_transcript_text(evidence: dict[str, Any] | None, index: int) -> str:
    if not evidence:
        return ""
    for episode in evidence.get("episodes", []):
        if episode.get("index") != index:
            continue
        transcript = episode.get("transcript") or {}
        source_value = transcript.get("path")
        if source_value:
            source_path = Path(source_value)
            if not source_path.is_absolute():
                source_path = ROOT / source_path
            if source_path.is_file():
                source = _read_json(source_path)
                segments = source.get("segments")
                if isinstance(segments, list) and segments:
                    # Display timestamps and speaker labels are not spoken words.
                    return " ".join(str(segment.get("text") or "") for segment in segments)
        return str(transcript.get("plain_text") or "")
    return ""


def _episode_transcript_is_untimed(evidence: dict[str, Any] | None, index: int) -> bool:
    if not evidence:
        return False
    for episode in evidence.get("episodes", []):
        if episode.get("index") != index:
            continue
        source_value = (episode.get("transcript") or {}).get("path")
        if not source_value:
            return False
        source_path = Path(source_value)
        if not source_path.is_absolute():
            source_path = ROOT / source_path
        if not source_path.is_file():
            return False
        segments = _read_json(source_path).get("segments")
        return bool(segments) and all(not segment.get("timestamp") for segment in segments)
    return False


def _quote_support_findings(section: dict[str, Any], transcript_text: str) -> list[Finding]:
    findings: list[Finding] = []
    block_match = KEY_QUOTE_BLOCK_RE.search(section["body"])
    if not block_match:
        return findings
    quote_block = block_match.group(1)
    forbidden = KEY_QUOTE_FORBIDDEN_RE.search(quote_block)
    if forbidden:
        findings.append(
            Finding(
                "error",
                f"情报 {section['number']} 的关键金句/结论含有时间戳或 Speaker 标记：{forbidden.group(0)}",
            )
        )
    if not transcript_text:
        return findings
    normalized_transcript = _normalize(transcript_text)
    for raw_quote in QUOTE_CANDIDATE_RE.findall(quote_block):
        quote = raw_quote.strip()
        # Only police likely direct English transcript quotes. Chinese translations and short labels are too noisy.
        ascii_words = re.findall(r"[A-Za-z][A-Za-z']+", quote)
        if len(ascii_words) < 4 or len(re.findall(r"[\u4e00-\u9fff]", quote)) > len(ascii_words):
            continue
        normalized_quote = _normalize(quote)
        if not normalized_quote:
            continue
        if normalized_quote in normalized_transcript:
            continue

        transcript_words = normalized_transcript.split()
        quote_words = normalized_quote.split()
        windows = (
            " ".join(transcript_words[start : start + len(quote_words) + 12])
            for start in range(0, max(len(transcript_words) - len(quote_words), 0), 20)
        )
        best_ratio = max((SequenceMatcher(None, normalized_quote, window).ratio() for window in windows), default=0.0)
        if best_ratio < 0.82:
            findings.append(
                Finding(
                    "warning",
                    f"情报 {section['number']} 的引号内容未在 transcript 中直接找到：{quote[:80]}",
                )
            )
    return findings


def _key_quote_quality_findings(section: dict[str, Any]) -> list[Finding]:
    block_match = KEY_QUOTE_BLOCK_RE.search(section["body"])
    if not block_match:
        return [Finding("error", f"情报 {section['number']} 缺少关键金句/结论区块。")]

    lines = block_match.group(1).splitlines()
    translation_indexes = [
        index for index, line in enumerate(lines) if ITALIC_TRANSLATION_RE.match(line)
    ]
    findings: list[Finding] = []
    if not 1 <= len(translation_indexes) <= 3:
        findings.append(
            Finding(
                "error",
                f"情报 {section['number']} 的关键金句必须为 1-3 条完整原句及翻译，当前为 {len(translation_indexes)} 条。",
            )
        )

    for index in translation_indexes:
        source_index = index - 1
        while source_index >= 0 and not lines[source_index].strip():
            source_index -= 1
        source = lines[source_index].strip() if source_index >= 0 else ""
        source = re.sub(r"^[-*+]\s+", "", source).strip().strip('"“”')
        ascii_words = re.findall(r"[A-Za-z][A-Za-z']+", source)
        han_count = len(re.findall(r"[\u4e00-\u9fff]", source))
        source_is_chinese = han_count > len(ascii_words)
        if (source_is_chinese and han_count < 8) or (not source_is_chinese and len(ascii_words) < 4):
            findings.append(
                Finding(
                    "error",
                    f"情报 {section['number']} 的关键金句疑似短回应或残句：{source[:80]}",
                )
            )
    return findings


def _evidence_translation_findings(section: dict[str, Any]) -> list[Finding]:
    lines = section["body"].splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if EVIDENCE_LABEL_RE.match(line.strip())) + 1
    except StopIteration:
        return [Finding("error", f"情报 {section['number']} 缺少证据锚点区块。")]

    findings: list[Finding] = []
    for index in range(start, len(lines)):
        match = EVIDENCE_ANCHOR_RE.match(lines[index].strip())
        if not match:
            continue
        body = match.group(1)
        if len(re.findall(r"[\u4e00-\u9fff]", body)) > len(re.findall(r"[A-Za-z][A-Za-z']+", body)):
            next_index = index + 1
            while next_index < len(lines) and not lines[next_index].strip():
                next_index += 1
            translation = lines[next_index] if next_index < len(lines) else ""
            if ITALIC_TRANSLATION_RE.match(translation) and len(re.findall(r"[A-Za-z][A-Za-z']+", translation)) >= 4:
                findings.append(
                    Finding("error", f"情报 {section['number']} 的中文原文证据锚点不应重复附英文译文。")
                )
            continue
        if len(re.findall(r"[A-Za-z][A-Za-z']+", body)) < 4:
            continue
        next_index = index + 1
        while next_index < len(lines) and not lines[next_index].strip():
            next_index += 1
        translation = lines[next_index] if next_index < len(lines) else ""
        if not ITALIC_CHINESE_RE.match(translation):
            timestamp = lines[index].split("]", 1)[0].lstrip("- [")
            findings.append(
                Finding(
                    "error",
                    f"情报 {section['number']} 的英文证据锚点 [{timestamp}] 后缺少无标签斜体中文翻译。",
                )
            )
    return findings


def check(report_path: Path, manifest_path: Path, evidence_path: Path | None = None) -> dict[str, Any]:
    manifest = _read_json(manifest_path)
    evidence = _read_json(evidence_path) if evidence_path else None
    report = report_path.read_text(encoding="utf-8")
    expected_episodes = manifest["episodes"] if "episodes" in manifest else manifest["new_episodes"]
    sections = _extract_sections(report)

    findings: list[Finding] = []
    missing_parts = [part for part in REQUIRED_PARTS if not re.search(rf"^##\s+{part}", report, re.MULTILINE)]
    for part in missing_parts:
        findings.append(Finding("error", f"研报缺少必要结构：{part}。"))

    h2_headings = re.findall(r"^##\s+(.+)$", report, re.MULTILINE)
    unexpected_h2 = [
        heading
        for heading in h2_headings
        if not any(heading.startswith(part) for part in REQUIRED_PARTS)
    ]
    if len(h2_headings) != len(REQUIRED_PARTS) or unexpected_h2:
        findings.append(
            Finding(
                "error",
                f"研报必须且只能有五个二级主部分；当前 {len(h2_headings)} 个，额外标题：{unexpected_h2}。",
            )
        )

    integrated_match = re.search(r"(?m)^##\s+第三部分.*\Z", report, re.DOTALL)
    if integrated_match and re.search(r"(?m)^#{3,6}\s+", integrated_match.group(0)):
        findings.append(Finding("error", "第三至第五部分的内部小标题必须是独立加粗行，不得使用 Markdown 标题。"))

    fifth_match = re.search(r"(?m)^##\s+第五部分.*\Z", report, re.DOTALL)
    if fifth_match and re.search(
        r"(?:必须|至少|超过|不低于|预留|退出条件).{0,16}"
        r"(?:百分之[零一二三四五六七八九十百千\d]+|\d+(?:\.\d+)?\s*%|[零一二三四五六七八九十百千\d]+\s*(?:个月|季度))",
        fifth_match.group(0),
    ):
        findings.append(Finding("error", "第五部分含固定百分比或期限指令，须核对来源并删除无依据阈值。"))

    stray_completion_headings = re.findall(
        r"^#{1,6}\s*第[一二三四五六七八九十]+部分(?:完成|完|结束)\s*$",
        report,
        re.MULTILINE,
    )
    for heading in stray_completion_headings:
        findings.append(Finding("error", f"研报包含无意义的重复收尾标题：{heading}。"))

    internal_metadata = re.findall(
        r"^(?:Run ID|Report Date|Word Count)[：:]|^\(Word Count[：:]",
        report,
        re.MULTILINE | re.IGNORECASE,
    )
    if internal_metadata:
        findings.append(Finding("error", "研报正文包含 Gemini 内部运行或字数自检元数据。"))

    expected_count = len(expected_episodes)
    actual_count = len(sections)
    if actual_count != expected_count:
        findings.append(Finding("error", f"Episode 数量不一致：Manifest {expected_count} 篇，研报 {actual_count} 篇。"))

    for expected_index, episode in enumerate(expected_episodes, 1):
        title = episode.get("episode_title") or episode.get("title")
        section = sections[expected_index - 1] if expected_index - 1 < len(sections) else None
        if not section:
            findings.append(Finding("error", f"缺少情报 {expected_index}：{title}"))
            continue

        if section["number"] != expected_index:
            findings.append(
                Finding("error", f"情报编号顺序错误：第 {expected_index} 个 section 写成了 情报 {section['number']}。")
            )

        report_title = _extract_field(TITLE_RE, section["body"])
        if _normalize(report_title) != _normalize(title):
            findings.append(
                Finding(
                    "error",
                    f"情报 {expected_index} 原始标题不匹配：期望 `{title}`，实际 `{report_title or '缺失'}`。",
                )
            )

        report_link = _extract_field(LINK_RE, section["body"])
        allowed_links = {
            str(episode.get("spotify_episode_url") or ""),
            str(episode.get("rss_episode_url") or ""),
            str(episode.get("episode_url") or ""),
            str(episode.get("audio_url") or ""),
        }
        evidence_episodes = (evidence or {}).get("episodes", [])
        evidence_episode = evidence_episodes[expected_index - 1] if len(evidence_episodes) >= expected_index else {}
        transcript = (
            evidence_episode.get("transcript") or {}
            if evidence_episode.get("guid") == episode.get("guid")
            else {}
        )
        transcript_url = str(transcript.get("episode_url") or "")
        transcript_id = str(transcript.get("spotify_episode_id") or "")
        if transcript_url and (not transcript_id or transcript_url.rstrip("/").endswith("/" + transcript_id)):
            allowed_links.add(transcript_url)
        allowed_links.discard("")
        if not report_link:
            findings.append(Finding("error", f"情报 {expected_index} 缺少原始链接。"))
        elif allowed_links and not any(link in report_link for link in allowed_links):
            findings.append(Finding("error", f"情报 {expected_index} 原始链接不在 Manifest 允许链接中：{report_link}"))

        if not _extract_field(TRANSCRIPT_SOURCE_RE, section["body"]):
            findings.append(Finding("error", f"情报 {expected_index} 缺少 Transcript 来源。"))

        for label in ("核心内容摘要", "情报价值点"):
            label_count = len(re.findall(rf"(?m)^-\s*{label}[：:]", section["body"]))
            if label_count != 1:
                findings.append(Finding("error", f"情报 {expected_index} 的{label}标签出现 {label_count} 次，必须恰好一次。"))

        summary_match = SUMMARY_BLOCK_RE.search(section["body"])
        value_match = VALUE_BLOCK_RE.search(section["body"])
        summary_text = summary_match.group(1) if summary_match else ""
        summary_length = len(re.sub(r"\s+", "", summary_text))
        value_length = len(re.sub(r"\s+", "", value_match.group(1))) if value_match else 0
        if not 800 <= summary_length <= 1150:
            findings.append(
                Finding(
                    "error",
                    f"情报 {expected_index} 核心内容摘要为 {summary_length} 字，目标是 850-1050 字，允许容差 800-1150 字。",
                )
            )
        summary_paragraphs = len([part for part in re.split(r"\n\s*\n", summary_text) if part.strip()])
        if not 3 <= summary_paragraphs <= 4:
            findings.append(
                Finding(
                    "error",
                    f"情报 {expected_index} 核心内容摘要为 {summary_paragraphs} 段，必须为 3-4 个完整自然段。",
                )
            )
        if not 320 <= value_length <= 550:
            findings.append(
                Finding(
                    "error",
                    f"情报 {expected_index} 情报价值点为 {value_length} 字，目标是 350-500 字，允许容差 320-550 字。",
                )
            )

        if _episode_transcript_is_untimed(evidence, expected_index):
            if TIMED_ANCHOR_RE.search(section["body"]):
                findings.append(Finding("error", f"情报 {expected_index} 的原文没有时间戳，不得编造时间码证据。"))
            paragraph_anchors = UNTIMED_ANCHOR_RE.findall(section["body"])
            if len(paragraph_anchors) < 3:
                findings.append(Finding("warning", f"情报 {expected_index} 原文段落证据少于 3 个：{len(paragraph_anchors)} 个。"))
        else:
            timestamps = TIMESTAMP_RE.findall(section["body"])
            if len(timestamps) < 3:
                findings.append(Finding("warning", f"情报 {expected_index} 时间戳证据少于 3 个：{len(timestamps)} 个。"))

        transcript_text = _episode_transcript_text(evidence, expected_index)
        findings.extend(_key_quote_quality_findings(section))
        findings.extend(_quote_support_findings(section, transcript_text))
        findings.extend(_evidence_translation_findings(section))

    extra_sections = sections[expected_count:]
    for section in extra_sections:
        findings.append(Finding("error", f"研报包含 Manifest 之外的额外 section：情报 {section['number']}。"))

    errors = sum(1 for finding in findings if finding.severity == "error")
    warnings = sum(1 for finding in findings if finding.severity == "warning")
    if errors:
        conclusion = "不通过"
    elif warnings:
        conclusion = "需修改"
    else:
        conclusion = "通过"

    return {
        "created_at": datetime.now().astimezone().isoformat(),
        "report_path": str(report_path),
        "manifest_path": str(manifest_path),
        "evidence_path": str(evidence_path) if evidence_path else None,
        "conclusion": conclusion,
        "episode_count": {"manifest": expected_count, "report": actual_count},
        "errors": errors,
        "warnings": warnings,
        "findings": [finding.__dict__ for finding in findings],
    }


def _write_markdown(path: Path, result: dict[str, Any]) -> None:
    lines = [
        "# Gemini Report Review",
        "",
        f"- 复查结论：{result['conclusion']}",
        f"- Episode 数量：Manifest {result['episode_count']['manifest']} 篇，研报 {result['episode_count']['report']} 篇",
        f"- Errors：{result['errors']}",
        f"- Warnings：{result['warnings']}",
        "",
        "## Findings",
        "",
    ]
    if result["findings"]:
        for index, finding in enumerate(result["findings"], 1):
            lines.append(f"{index}. [{finding['severity']}] {finding['message']}")
    else:
        lines.append("No structural issues found.")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a Gemini podcast report against the manifest and evidence.")
    parser.add_argument("report", type=Path, help="Gemini report Markdown file.")
    parser.add_argument("--manifest", type=Path, help="Episode manifest JSON. Defaults to the latest package manifest.")
    parser.add_argument("--evidence", type=Path, help="Full transcript evidence JSON.")
    parser.add_argument("--output-json", type=Path, help="Review JSON output path.")
    parser.add_argument("--output-md", type=Path, help="Review Markdown output path.")
    args = parser.parse_args()

    manifest_path = args.manifest or _latest_manifest()
    result = check(args.report, manifest_path, args.evidence)
    run_id = _read_json(manifest_path).get("run_id", "unknown-run")
    output_json = args.output_json or ROOT / "data" / "runs" / f"{run_id}-gemini-review.json"
    output_md = args.output_md or ROOT / "reports" / "markdown" / f"{run_id}-gemini-review.md"
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_markdown(output_md, result)

    print(output_json)
    print(output_md)
    print(result["conclusion"])


if __name__ == "__main__":
    main()

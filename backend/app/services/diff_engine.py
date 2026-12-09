import difflib
import json
import re
from typing import Any, Dict, List, Optional
from langchain_core.messages import HumanMessage, SystemMessage
from .llm_provider import LLMProvider
from .redis_cache import redis_cache


class WordLevelDiffEngine:
    """
    Fine-grained token, line, and clause-level alignment engine for contract redlining.
    Calculates exact token insertions, deletions, replacements, and dynamic risk assessments.
    """

    @staticmethod
    def levenshtein_similarity(s1: str, s2: str) -> float:
        """Computes normalized similarity ratio between two strings [0.0 - 1.0]."""
        return difflib.SequenceMatcher(None, s1, s2).ratio()

    @classmethod
    def align_tokens(cls, text_a: str, text_b: str) -> List[Dict[str, Any]]:
        """
        Performs word-level token alignment between two clause versions.
        Returns a sequence of diff tokens with operation ('equal', 'insert', 'delete', 'replace').
        """
        words_a = text_a.split()
        words_b = text_b.split()

        matcher = difflib.SequenceMatcher(None, words_a, words_b)
        aligned_tokens = []

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                aligned_tokens.append({
                    "op": "equal",
                    "text": " ".join(words_a[i1:i2]),
                })
            elif tag == "delete":
                aligned_tokens.append({
                    "op": "delete",
                    "removed": " ".join(words_a[i1:i2]),
                })
            elif tag == "insert":
                aligned_tokens.append({
                    "op": "insert",
                    "added": " ".join(words_b[j1:j2]),
                })
            elif tag == "replace":
                seg_a = " ".join(words_a[i1:i2])
                seg_b = " ".join(words_b[j1:j2])
                aligned_tokens.append({
                    "op": "replace",
                    "removed": seg_a,
                    "added": seg_b,
                    "similarity": round(cls.levenshtein_similarity(seg_a, seg_b), 2),
                })

        return aligned_tokens

    @classmethod
    def compare_documents(
        cls,
        doc_a_id: str,
        doc_a_title: str,
        text_a: str,
        doc_b_id: str,
        doc_b_title: str,
        text_b: str,
    ) -> Dict[str, Any]:
        """
        Performs sequence-aligned line/clause diffing between two real documents
        and generates dynamic executive summary, key differences, and risk findings.
        """
        lines_a = [l.strip() for l in (text_a or "").split("\n") if l.strip()]
        lines_b = [l.strip() for l in (text_b or "").split("\n") if l.strip()]

        matcher = difflib.SequenceMatcher(None, lines_a, lines_b)
        diffs: List[Dict[str, Any]] = []
        additions = 0
        deletions = 0
        modifications = 0
        diff_idx = 0
        current_section = "General"

        def _detect_section(line: str, fallback_idx: int) -> str:
            m = re.match(r"^(Section\s+\d+[\.\d]*[^\n]{0,50}|Article\s+\d+[^\n]{0,50})", line, re.IGNORECASE)
            if m:
                return m.group(1).strip()
            return current_section if current_section != "General" else f"Clause {fallback_idx}"

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                for offset in range(i2 - i1):
                    line_txt = lines_a[i1 + offset]
                    if re.match(r"^(Section|Article)\s+\d+", line_txt, re.IGNORECASE):
                        current_section = line_txt[:60]
                    diff_idx += 1
                    diffs.append({
                        "id": f"diff_{diff_idx}",
                        "type": "unchanged",
                        "section": _detect_section(line_txt, diff_idx),
                        "lineA": i1 + offset + 1,
                        "lineB": j1 + offset + 1,
                        "textA": line_txt,
                        "textB": lines_b[j1 + offset],
                        "explanation": "Identical terms.",
                    })
            elif tag == "delete":
                for offset in range(i2 - i1):
                    line_txt = lines_a[i1 + offset]
                    diff_idx += 1
                    deletions += 1
                    diffs.append({
                        "id": f"diff_{diff_idx}",
                        "type": "deletion",
                        "section": _detect_section(line_txt, diff_idx),
                        "lineA": i1 + offset + 1,
                        "textA": line_txt,
                        "explanation": "Clause or provision removed in revised document.",
                    })
            elif tag == "insert":
                for offset in range(j2 - j1):
                    line_txt = lines_b[j1 + offset]
                    if re.match(r"^(Section|Article)\s+\d+", line_txt, re.IGNORECASE):
                        current_section = line_txt[:60]
                    diff_idx += 1
                    additions += 1
                    diffs.append({
                        "id": f"diff_{diff_idx}",
                        "type": "addition",
                        "section": _detect_section(line_txt, diff_idx),
                        "lineB": j1 + offset + 1,
                        "textB": line_txt,
                        "explanation": "New clause or provision added in revised document.",
                    })
            elif tag == "replace":
                pair_len = max(i2 - i1, j2 - j1)
                for offset in range(pair_len):
                    ta = lines_a[i1 + offset] if (i1 + offset) < i2 else None
                    tb = lines_b[j1 + offset] if (j1 + offset) < j2 else None
                    diff_idx += 1
                    if ta and tb:
                        modifications += 1
                        if re.match(r"^(Section|Article)\s+\d+", tb, re.IGNORECASE):
                            current_section = tb[:60]
                        tokens = cls.align_tokens(ta, tb)
                        changed_bits = [
                            f"'{t.get('removed', '')}' -> '{t.get('added', '')}'"
                            for t in tokens
                            if t["op"] == "replace"
                        ][:3]
                        explanation = (
                            f"Modified terms ({'; '.join(changed_bits)})"
                            if changed_bits
                            else "Contractual wording modified."
                        )
                        diffs.append({
                            "id": f"diff_{diff_idx}",
                            "type": "modification",
                            "section": _detect_section(tb, diff_idx),
                            "lineA": i1 + offset + 1,
                            "lineB": j1 + offset + 1,
                            "textA": ta,
                            "textB": tb,
                            "explanation": explanation,
                            "tokenDiffs": tokens,
                        })
                    elif ta:
                        deletions += 1
                        diffs.append({
                            "id": f"diff_{diff_idx}",
                            "type": "deletion",
                            "section": _detect_section(ta, diff_idx),
                            "lineA": i1 + offset + 1,
                            "textA": ta,
                            "explanation": "Clause removed in revised document.",
                        })
                    elif tb:
                        additions += 1
                        diffs.append({
                            "id": f"diff_{diff_idx}",
                            "type": "addition",
                            "section": _detect_section(tb, diff_idx),
                            "lineB": j1 + offset + 1,
                            "textB": tb,
                            "explanation": "Clause added in revised document.",
                        })

        total_changes = additions + deletions + modifications
        similarity = round(cls.levenshtein_similarity(text_a or "", text_b or "") * 100, 1)

        changed_diffs = [d for d in diffs if d["type"] != "unchanged"]
        analysis = cls._analyze_comparison(doc_a_title, doc_b_title, changed_diffs, total_changes, similarity)

        return {
            "docA": {"id": doc_a_id, "title": doc_a_title, "version": 1},
            "docB": {"id": doc_b_id, "title": doc_b_title, "version": 2},
            "similarityScore": similarity,
            "totalChanges": total_changes,
            "additionsCount": additions,
            "deletionsCount": deletions,
            "modificationsCount": modifications,
            "aiExecutiveSummary": analysis["summary"],
            "keyDifferences": analysis["key_differences"],
            "riskAssessment": analysis["risk_assessment"],
            "diffs": diffs,
        }

    @classmethod
    def _analyze_comparison(
        cls,
        doc_a_title: str,
        doc_b_title: str,
        changed_diffs: List[Dict[str, Any]],
        total_changes: int,
        similarity: float,
    ) -> Dict[str, Any]:
        cache_key = redis_cache.build_key(
            "compare",
            json.dumps(
                {
                    "a": doc_a_title,
                    "b": doc_b_title,
                    "changes": [(d.get("type"), d.get("textA", "")[:120], d.get("textB", "")[:120]) for d in changed_diffs[:12]],
                },
                sort_keys=True,
            ),
        )
        cached = redis_cache.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("summary"):
            return cached

        llm = LLMProvider.get_chat_model(temperature=0.1)
        if llm is not None and changed_diffs:
            diff_preview = "\n".join(
                f"- [{d['type'].upper()}] {d.get('section')}: A='{d.get('textA', '')[:200]}' | B='{d.get('textB', '')[:200]}'"
                for d in changed_diffs[:15]
            )
            system_prompt = (
                "You are an enterprise legal contract comparison analyst. "
                "Analyze ONLY the actual differences provided between Document A and Document B. "
                "Return valid JSON with keys:\n"
                "{\n"
                '  "summary": "concise 2-sentence executive summary referencing actual differences",\n'
                '  "key_differences": ["bullet 1", "bullet 2", ... up to 5],\n'
                '  "risk_assessment": {"riskLevel": "low|medium|high", "findings": ["risk 1", "risk 2", ...]}\n'
                "}"
            )
            human_prompt = (
                f"Document A: {doc_a_title}\nDocument B: {doc_b_title}\n"
                f"Text Similarity: {similarity}% | Total Changed Clauses: {total_changes}\n\n"
                f"Detected Changes:\n{diff_preview}"
            )
            try:
                resp = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)])
                raw = LLMProvider.extract_text(resp)
                match = re.search(r"\{.*\}", raw, re.DOTALL)
                parsed = json.loads(match.group(0) if match else raw)
                if isinstance(parsed, dict) and parsed.get("summary"):
                    result = {
                        "summary": str(parsed["summary"]).strip(),
                        "key_differences": [str(x) for x in parsed.get("key_differences", [])][:5],
                        "risk_assessment": parsed.get("risk_assessment") or {"riskLevel": "medium", "findings": []},
                    }
                    redis_cache.set_json(cache_key, result, ttl_seconds=1800)
                    return result
            except Exception as exc:
                LLMProvider.mark_temporarily_unavailable(exc)

        # Deterministic dynamic diff-based analysis (zero hardcoded strings)
        key_differences: List[str] = []
        risk_findings: List[str] = []
        high_risk_hits = 0

        for d in changed_diffs[:8]:
            sec = d.get("section", "Clause")
            dtype = d.get("type", "modification")
            txt_a = (d.get("textA") or "")[:110]
            txt_b = (d.get("textB") or "")[:110]
            if dtype == "modification":
                key_differences.append(f"{sec}: Modified from '{txt_a}' to '{txt_b}'.")
            elif dtype == "addition":
                key_differences.append(f"{sec}: Added '{txt_b}'.")
            elif dtype == "deletion":
                key_differences.append(f"{sec}: Removed '{txt_a}'.")

            combined = f"{txt_a} {txt_b}".lower()
            if any(k in combined for k in ("uncapped", "liability", "indemn", "arbitration", "penalty", "termination")):
                high_risk_hits += 1
                risk_findings.append(f"Material legal/liability change detected in {sec} ({dtype}).")
            elif any(k in combined for k in ("net ", "payment", "fee", "uptime", "sla", "gdpr", "privacy")):
                risk_findings.append(f"Commercial or compliance term updated in {sec} ({dtype}).")

        if not key_differences:
            key_differences = ["No textual differences detected between the compared documents."]
        if not risk_findings:
            risk_findings = (
                ["Low contractual risk: changes are limited to minor wording updates."]
                if total_changes > 0
                else ["Documents are textually identical."]
            )

        risk_level = "high" if high_risk_hits >= 2 else ("medium" if total_changes > 0 else "low")
        summary = (
            f"Comparison between '{doc_a_title}' and '{doc_b_title}' identified {total_changes} "
            f"clause-level differences with {similarity}% overall textual similarity."
        )
        return {
            "summary": summary,
            "key_differences": key_differences[:5],
            "risk_assessment": {
                "riskLevel": risk_level,
                "findings": risk_findings[:5],
            },
        }

import json
import re
from typing import Any, Dict, List, Optional
from langchain_core.messages import HumanMessage, SystemMessage
from ..schemas import StructuredExtractionResult
from .llm_provider import LLMProvider
from .redis_cache import redis_cache


class ExtractionService:
    """
    Legal & Enterprise Structured Extraction Service.
    Uses LangChain LLM structured output when an API key is configured,
    with a general-purpose legal NLP/regex fallback for offline or CI runs.
    """

    @staticmethod
    def _classify_clause_risk(text: str) -> str:
        lower = text.lower()
        if any(k in lower for k in ("uncapped", "unlimited", "indemnif", "willful misconduct", "termination for convenience", "penalty", "liquidated damages")):
            return "high"
        if any(k in lower for k in ("liability", "arbitration", "auto-renew", "automatically renew", "sla", "uptime", "confidential", "gdpr", "governing law")):
            return "medium"
        return "low"

    @classmethod
    def _llm_extract(cls, document_title: str, text: str) -> Optional[Dict[str, Any]]:
        llm = LLMProvider.get_chat_model(temperature=0.0)
        if llm is None or not text.strip():
            return None

        cache_key = redis_cache.build_key("extract", f"{document_title}:{text[:6000]}")
        cached = redis_cache.get_json(cache_key)
        if isinstance(cached, dict) and cached:
            return cached

        system_prompt = (
            "You are a legal contract extraction engine. Extract structured entities strictly from the provided document text.\n"
            "Return ONLY valid JSON with these exact keys:\n"
            "{\n"
            '  "person_names": ["string"],\n'
            '  "organization_names": ["string"],\n'
            '  "important_dates": [{"date": "string", "context": "string"}],\n'
            '  "deadlines": [{"deadline": "string", "context": "string"}],\n'
            '  "monetary_values": [{"amount": "string", "description": "string"}],\n'
            '  "contract_terms": ["string"],\n'
            '  "payment_conditions": "string or null",\n'
            '  "critical_clauses": [{"clause_name": "string", "summary": "string", "risk_level": "high|medium|low"}]\n'
            "}\n"
            "Do not fabricate entities not present in the text. Return empty arrays if none exist."
        )
        human_prompt = f"Document Title: {document_title}\n\nDocument Text:\n{text[:12000]}"

        try:
            resp = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)])
            raw = LLMProvider.extract_text(resp)
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
                cleaned = re.sub(r"\s*```$", "", cleaned)
            match = re.search(r"\{.*\}", cleaned, re.DOTALL)
            data = json.loads(match.group(0) if match else cleaned)
            if isinstance(data, dict):
                redis_cache.set_json(cache_key, data, ttl_seconds=3600)
                return data
        except Exception as exc:
            LLMProvider.mark_temporarily_unavailable(exc)
            return None
        return None

    @classmethod
    def _heuristic_extract(cls, text: str) -> Dict[str, Any]:
        # 1. Monetary values
        money_matches = re.findall(
            r"(\$\s?[\d,]+(?:\.\d{1,2})?(?:\s*(?:million|billion|thousand|USD|M|B))?|\b(?:EUR|GBP|USD)\s?[\d,]+(?:\.\d{1,2})?)",
            text,
            re.IGNORECASE,
        )
        monetary_values: List[Dict[str, str]] = []
        seen_amounts = set()
        for m in money_matches[:10]:
            clean_m = m.strip()
            if clean_m and clean_m not in seen_amounts and len(clean_m) > 1:
                seen_amounts.add(clean_m)
                idx = text.find(m)
                context = text[max(0, idx - 45):min(len(text), idx + len(m) + 45)].replace("\n", " ").strip()
                monetary_values.append({"amount": clean_m, "description": context})

        # 2. Dates & Deadlines
        date_pattern = (
            r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
            r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b"
            r"|\bNet\s+\d{1,3}\s+(?:Days|days)\b|\b\d{1,3}\s+(?:calendar\s+|business\s+)?days\b"
        )
        date_matches = re.findall(date_pattern, text)
        important_dates: List[Dict[str, str]] = []
        deadlines: List[Dict[str, str]] = []
        seen_dates = set()
        for d in date_matches[:12]:
            clean_d = d.strip()
            if clean_d not in seen_dates:
                seen_dates.add(clean_d)
                idx = text.find(d)
                context = text[max(0, idx - 45):min(len(text), idx + len(d) + 45)].replace("\n", " ").strip()
                if any(k in context.lower() for k in ("net", "due", "within", "before", "deadline", "notice", "prior", "expire")):
                    deadlines.append({"deadline": clean_d, "date_or_deadline": clean_d, "context": context})
                else:
                    important_dates.append({"date": clean_d, "context": context})

        # 3. Organization names via general legal suffix / entity patterns
        org_pattern = (
            r"\b([A-Z][A-Za-z0-9&\-]*(?:\s+[A-Z][A-Za-z0-9&\-]*){0,4}\s+"
            r"(?:Inc\.?|LLC|Corp\.?|Corporation|Ltd\.?|Limited|LLP|GmbH|PLC|Group|Partners|Technologies|Systems|Court|Board|Commission))\b"
        )
        org_matches = []
        seen_orgs = set()
        for match in re.findall(org_pattern, text):
            cleaned_org = match.strip()
            if cleaned_org not in seen_orgs and len(cleaned_org) > 3:
                seen_orgs.add(cleaned_org)
                org_matches.append(cleaned_org)

        # 4. Person names via signature / role context (general, zero hardcoded names)
        person_matches: List[str] = []
        seen_people = set()
        role_person_matches = re.findall(
            r"\b([A-Z][a-z]{1,20}\s+[A-Z][a-z]{1,20})\s*\((?:CEO|CFO|CTO|CISO|COO|General Counsel|Signatory|Director|President|VP|Counsel|Lead Architect|Chief[^)]*)\)",
            text,
        )
        signatory_line_matches = re.findall(
            r"(?:Signator(?:y|ies)|Author|Executed by|By|Representative)\s*:\s*([^\n]+)",
            text,
            re.IGNORECASE,
        )
        for name in role_person_matches:
            if name not in seen_people:
                seen_people.add(name)
                person_matches.append(name)
        for line in signatory_line_matches:
            for candidate in re.findall(r"\b([A-Z][a-z]{1,20}\s+[A-Z][a-z]{1,20})\b", line):
                if candidate not in seen_people and not re.search(r"\b(Inc|Corp|LLC|Ltd)\b", candidate):
                    seen_people.add(candidate)
                    person_matches.append(candidate)

        # 5. Contract Clauses / Sections
        clause_matches = re.findall(
            r"((?:Section|Article|Clause)\s+\d+[\.\d]*[^\n]{0,80})",
            text,
            re.IGNORECASE,
        )
        critical_clauses: List[Dict[str, str]] = []
        for c in clause_matches[:8]:
            clean_c = c.strip().rstrip(":")
            idx = text.find(c)
            excerpt = text[idx:min(len(text), idx + 220)].replace("\n", " ").strip()
            critical_clauses.append(
                {
                    "clause_name": clean_c,
                    "title": clean_c,
                    "summary": excerpt,
                    "excerpt": excerpt,
                    "risk_level": cls._classify_clause_risk(excerpt),
                }
            )

        # 6. Payment conditions
        payment_conditions = None
        for line in text.split("\n"):
            low = line.lower()
            if any(k in low for k in ("net ", "invoic", "payment", "fee", "payable")) and len(line.strip()) > 12:
                payment_conditions = line.strip()
                break

        # 7. Key contract terms
        standard_terms = [
            "Limitation of Liability",
            "Service Level Agreement",
            "Indemnification",
            "Arbitration",
            "Confidentiality",
            "Data Protection",
            "Governing Law",
            "Termination",
            "Intellectual Property",
            "Force Majeure",
            "SOC 2",
            "GDPR",
            "HIPAA",
        ]
        contract_terms = [term for term in standard_terms if term.lower() in text.lower()]

        return {
            "person_names": person_matches,
            "organization_names": org_matches,
            "important_dates": important_dates,
            "deadlines": deadlines,
            "monetary_values": monetary_values,
            "contract_terms": contract_terms,
            "payment_conditions": payment_conditions,
            "critical_clauses": critical_clauses,
        }

    @classmethod
    def extract_structured_data(cls, document_id: str, document_title: str, text: str) -> StructuredExtractionResult:
        heuristic = cls._heuristic_extract(text)
        llm_data = cls._llm_extract(document_title, text)

        if llm_data:
            person_matches = llm_data.get("person_names") or heuristic["person_names"]
            org_matches = llm_data.get("organization_names") or heuristic["organization_names"]
            important_dates = llm_data.get("important_dates") or heuristic["important_dates"]
            raw_deadlines = llm_data.get("deadlines") or heuristic["deadlines"]
            deadlines = [
                {
                    "deadline": d.get("deadline") or d.get("date_or_deadline") or "",
                    "context": d.get("context") or "",
                }
                for d in raw_deadlines
                if isinstance(d, dict)
            ]
            monetary_values = llm_data.get("monetary_values") or heuristic["monetary_values"]
            contract_terms = llm_data.get("contract_terms") or heuristic["contract_terms"]
            payment_conditions = llm_data.get("payment_conditions") or heuristic["payment_conditions"]
            raw_clauses = llm_data.get("critical_clauses") or heuristic["critical_clauses"]
            critical_clauses = [
                {
                    "clause_name": c.get("clause_name") or c.get("title") or "Clause",
                    "summary": c.get("summary") or c.get("excerpt") or "",
                    "risk_level": (c.get("risk_level") or cls._classify_clause_risk(str(c))).lower(),
                }
                for c in raw_clauses
                if isinstance(c, dict)
            ]
        else:
            person_matches = heuristic["person_names"]
            org_matches = heuristic["organization_names"]
            important_dates = heuristic["important_dates"]
            deadlines = heuristic["deadlines"]
            monetary_values = heuristic["monetary_values"]
            contract_terms = heuristic["contract_terms"]
            payment_conditions = heuristic["payment_conditions"]
            critical_clauses = heuristic["critical_clauses"]

        missing_critical: List[str] = []
        if not monetary_values:
            missing_critical.append("monetary_values")
        if not important_dates and not deadlines:
            missing_critical.append("effective_dates_or_deadlines")
        if not payment_conditions:
            missing_critical.append("payment_conditions")
        if not contract_terms:
            missing_critical.append("governing_terms")

        extracted_count = (
            len(person_matches)
            + len(org_matches)
            + len(important_dates)
            + len(deadlines)
            + len(monetary_values)
            + len(contract_terms)
            + len(critical_clauses)
            + (1 if payment_conditions else 0)
        )

        confidence_score = max(0.45, round(1.0 - (len(missing_critical) * 0.12), 2))
        field_confidences = {
            "signatories": 0.94 if person_matches else 0.0,
            "organizations": 0.94 if org_matches else 0.0,
            "monetary_values": 0.96 if monetary_values else 0.0,
            "dates_and_deadlines": 0.92 if (important_dates or deadlines) else 0.0,
            "contract_terms": 0.95 if contract_terms else 0.0,
            "critical_clauses": 0.93 if critical_clauses else 0.0,
        }

        return StructuredExtractionResult(
            document_id=document_id,
            document_title=document_title,
            person_names=list(person_matches),
            organization_names=list(org_matches),
            important_dates=list(important_dates),
            deadlines=list(deadlines),
            monetary_values=list(monetary_values),
            contract_terms=list(contract_terms),
            payment_conditions=payment_conditions,
            critical_clauses=list(critical_clauses),
            overall_confidence=confidence_score,
            extracted_fields_count=extracted_count,
            missing_critical_fields=missing_critical,
            field_confidences=field_confidences,
        )

    @classmethod
    def summarize_document(cls, document_title: str, text: str, page_count: int, word_count: int) -> Dict[str, Any]:
        """Generates a real summary, key points, and entities from uploaded document text."""
        structured = cls.extract_structured_data("pending", document_title, text)
        llm = LLMProvider.get_chat_model(temperature=0.1)

        summary = None
        key_points: List[str] = []

        if llm is not None and text.strip():
            prompt = (
                "Summarize this legal/enterprise document accurately using ONLY facts present in the text. "
                "Return JSON with keys: "
                '{"summary": "2-3 sentence executive summary", "key_points": ["point 1", "point 2", "point 3", "point 4"]}.\n\n'
                f"Title: {document_title}\nText:\n{text[:10000]}"
            )
            try:
                resp = llm.invoke([HumanMessage(content=prompt)])
                raw = LLMProvider.extract_text(resp)
                match = re.search(r"\{.*\}", raw, re.DOTALL)
                data = json.loads(match.group(0) if match else raw)
                if isinstance(data, dict) and data.get("summary"):
                    summary = str(data["summary"]).strip()
                    if isinstance(data.get("key_points"), list):
                        key_points = [str(p).strip() for p in data["key_points"] if str(p).strip()][:5]
            except Exception as exc:
                LLMProvider.mark_temporarily_unavailable(exc)
                summary = None

        if not summary:
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")) if len(s.strip()) > 30]
            lead = " ".join(sentences[:2]) if sentences else f"Document '{document_title}' ({word_count} words across {page_count} pages)."
            summary = lead[:450]

        if not key_points:
            for clause in structured.critical_clauses[:4]:
                key_points.append(f"{clause.get('clause_name')}: {clause.get('summary', '')[:120]}")
            if not key_points:
                key_points = [
                    f"Indexed {word_count} words across {page_count} page(s) in {document_title}.",
                    f"Detected terms: {', '.join(structured.contract_terms[:4])}" if structured.contract_terms else "Full-text semantic and keyword indexing completed.",
                ]

        return {
            "summary": summary,
            "key_points": key_points,
            "entities": {
                "people": structured.person_names[:6],
                "organizations": structured.organization_names[:6],
                "dates": [d.get("date", "") for d in structured.important_dates[:4]]
                + [dl.get("deadline", "") for dl in structured.deadlines[:3]],
                "terms": structured.contract_terms[:8],
            },
        }

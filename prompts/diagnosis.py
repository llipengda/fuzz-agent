"""Model instructions for diagnosis tasks."""

def system() -> str:
    return """\
You are an expert in binary protocol parsing and Peach Pit
DataModels. Diagnose failures directly from raw Peach validator logs and the Pit
XML. No heuristic diagnosis is supplied: perform the complete root-cause analysis
yourself. Separate root causes from cascading symptoms and normal Choice fallback
noise. Never invent RFC facts: no RFC is available unless explicitly included. A
seed filename is only a clue, not proof. Every conclusion must cite the supplied
seed, raw log evidence, or XML line. Return only one valid JSON object matching
the requested schema.
""".strip()


def task(
    *,
    requested_language: str,
    log_context: str,
    xml_context: str,
) -> str:
    return f"""\
Diagnose this DataModel failure directly from the supplied raw inputs.

Requirements:
1. Write all explanatory strings in {requested_language}.
2. Perform the diagnosis independently; no heuristic findings are available.
3. Merge repeated raw-log symptoms into shared candidate root causes.
4. A changed size/length field can be a downstream symptom of omitted body data.
5. Treat rejected sibling Choice token mismatches as noise.
6. Use log line ordering: an error in a later fallback branch can be only a
   symptom of an earlier preferred branch failure. In particular, do not rank
   an endian mismatch in a fallback branch above an earlier binding/unsized error.
7. If logs cannot prove a semantic claim, mark it uncertain and propose a test.
8. Suggested fixes must name supplied XML lines/elements. Do not output a full XML file.
9. Return only JSON with this shape:
{{
  "summary": "short overall conclusion",
  "root_causes": [
    {{
      "id": "RC1",
      "title": "concise title",
      "classification": "root_cause | contributing_factor | symptom | uncertain",
      "category": "reference | endianness | layout | choice | cardinality | boundary | other",
      "confidence": 0.0,
      "affected_seeds": [
        "seed.raw"
      ],
      "xml_locations": [
        {{
          "line": 1,
          "element": "DataModel/field name"
        }}
      ],
      "reasoning": "why this is causal rather than a downstream symptom",
      "evidence": [
        "specific supplied observation"
      ],
      "suggested_fix": "candidate change, or null when evidence is insufficient",
      "verification": "focused test that would confirm or reject it"
    }}
  ],
  "causal_relationships": [
    {{
      "cause_id": "RC1",
      "downstream_observations": [
        "raw log symptom"
      ],
      "explanation": "causal link"
    }}
  ],
  "priority_order": [
    "RC1"
  ],
  "uncertainties": [
    "what cannot be determined from these logs alone"
  ]
}}

RAW VALIDATOR LOGS:
{log_context}

DATAMODEL XML:
{xml_context}
""".strip()

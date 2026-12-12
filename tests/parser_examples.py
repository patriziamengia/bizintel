"""Example requests for the T-04 parser, shared by the offline and the live tests.

`model_answer` is the answer a correct model gives (used by the offline tests).
`expect` lists what the final `Intent` must contain; the live test checks the same fields.
"""

from dataclasses import dataclass, field

from bizintel.request_parser import JobAdSource

LONZA_AD = """Head S&OP Integrated Biologics (m/f/d)
Lonza AG, Basel, Switzerland
You lead the Sales & Operations Planning process for the Integrated Biologics business ..."""


@dataclass
class Example:
    id: str
    request: str
    model_answer: dict
    expect: dict
    needs_clarification: bool = False
    pasted: str | None = None
    live_expect: dict = field(default_factory=dict)  # looser checks for the real model


EXAMPLES = [
    Example(
        id="portal_roche_sop",
        request="do a background check for the job portal ad for Roche S&OP position",
        model_answer={
            "company": "Roche",
            "role_title": "S&OP",
            "function_focus": ["Supply Chain Planning", "Operations"],
            "job_ad_source": "portal",
            "ad_reference": "Roche S&OP",
        },
        expect={
            "company": "Roche",
            "job_ad_source": JobAdSource.PORTAL,
            "function_focus": ["Supply Chain Planning", "Operations"],
            "region": None,
        },
    ),
    Example(
        id="bare_url",
        request="https://careers.example.com/job/12345",
        model_answer={
            "job_ad_source": "url",
            "ad_reference": "https://careers.example.com/job/12345",
        },
        expect={
            "company": None,
            "job_ad_source": JobAdSource.URL,
            "ad_reference": "https://careers.example.com/job/12345",
        },
    ),
    Example(
        id="pasted_lonza",
        request="Lonza, Head S&OP Integrated Biologics, Basel",
        pasted=LONZA_AD,
        model_answer={
            "company": "Lonza",
            "role_title": "Head S&OP Integrated Biologics",
            "function_focus": ["Supply Chain Planning", "Operations"],
            "region": "Basel",
            "job_ad_source": "pasted",
        },
        expect={
            "company": "Lonza",
            "region": "Basel",
            "job_ad_source": JobAdSource.PASTED,
            "ad_reference": None,
        },
    ),
    Example(
        id="german",
        request=(
            "Bitte mach einen Hintergrundcheck zur Stelle Leiter IT-Finance bei Novartis in Zürich"
        ),
        model_answer={
            "company": "Novartis",
            "role_title": "Leiter IT-Finance",
            "function_focus": ["IT", "Finance"],
            "region": "Zürich",
            "request_language": "de",
        },
        expect={
            "company": "Novartis",
            "function_focus": ["IT", "Finance"],
            "region": "Zürich",
            "request_language": "de",
            "job_ad_source": JobAdSource.NONE,
        },
    ),
    Example(
        id="french",
        request="vérification pour le poste de contrôleur financier chez Nestlé à Vevey",
        model_answer={
            "company": "Nestlé",
            "role_title": "Contrôleur financier",
            "function_focus": ["Finance"],
            "region": "Vevey",
            "request_language": "fr",
        },
        expect={"company": "Nestlé", "region": "Vevey", "request_language": "fr"},
    ),
    Example(
        id="no_role",
        request="background check on Lonza",
        model_answer={"company": "Lonza"},
        expect={"company": "Lonza", "role_title": None, "function_focus": []},
    ),
    Example(
        id="no_company",
        request="check the pharma job in Basel",
        model_answer={
            "region": "Basel",
            "clarification_question": "Which company is the pharma job in Basel with?",
        },
        expect={"company": None, "region": "Basel"},
        needs_clarification=True,
    ),
    Example(
        id="two_companies",
        request="the IT finance role at Roche or Novartis, I forgot which",
        model_answer={
            "function_focus": ["IT", "Finance"],
            "clarification_question": "Is the IT finance role at Roche or at Novartis?",
        },
        expect={"company": None},
        needs_clarification=True,
    ),
    Example(
        id="url_in_sentence",
        request=(
            "background check for this ad https://jobs.lonza.com/job/Basel/Head-S-OP/123, thanks"
        ),
        model_answer={
            "company": "Lonza",
            "role_title": "Head S&OP",
            "function_focus": ["Supply Chain Planning", "Operations"],
            "region": "Basel",
            "job_ad_source": "url",
            "ad_reference": "https://jobs.lonza.com/job/Basel/Head-S-OP/123",
        },
        expect={
            "job_ad_source": JobAdSource.URL,
            "ad_reference": "https://jobs.lonza.com/job/Basel/Head-S-OP/123",
        },
    ),
    Example(
        id="empty",
        request="",
        model_answer={},
        expect={"company": None},
        needs_clarification=True,
    ),
]

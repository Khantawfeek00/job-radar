"""Shortlist score: how likely a recruiter or ATS screen shortlists this resume for this job. Free, no AI.

Keyword table, required/preferred detection and matching come from the tailor-resume-to-jd skill
(Khantawfeek00/Resume, .agents/skills/tailor-resume-to-jd/scripts/jd_keywords.py), so the score measures the same
coverage the tailored resume is validated against.

  knock-outs (any -> band Low, score capped at 30):
    job asks more than your years + 2 | a required language you lack, and the job never mentions Java
  score = 55% required keyword coverage + 15% overall coverage + 15% experience fit + 10% title fit + 5% freshness
  band  = High >= 75, Medium >= 55, else Low
Weights are a starting guess: tune them with the Applied/Outcome columns in the sheet.
"""
import datetime as dt
import json
import re
from collections import OrderedDict

# ---- from tailor-resume-to-jd/scripts/jd_keywords.py (keep in sync) ----
TECH = {
    "Java": [r"\bjava\b(?!\s*script)"],
    "Java 17": [r"\bjava\s*17\b"], "Java 21": [r"\bjava\s*21\b"], "Java 8": [r"\bjava\s*8\b"], "Java 11": [r"\bjava\s*11\b"],
    "Spring Boot": [r"\bspring\s*boot\b"], "Spring": [r"\bspring\b(?!\s*(boot|security|data|cloud|mvc|ai|batch|webflux))"],
    "Spring MVC": [r"\bspring\s*mvc\b"], "Spring Security": [r"\bspring\s*security\b"],
    "Spring Data JPA": [r"\bspring\s*data\b", r"\bjpa\b"], "Spring Cloud": [r"\bspring\s*cloud\b"],
    "Spring AI": [r"\bspring\s*ai\b"], "Spring Batch": [r"\bspring\s*batch\b"], "Spring WebFlux": [r"\bwebflux\b", r"\breactive\b"],
    "Hibernate": [r"\bhibernate\b"], "Microservices": [r"\bmicro\s*-?\s*services?\b"],
    "REST APIs": [r"\brest(ful)?\b", r"\brest\s*apis?\b"], "GraphQL": [r"\bgraphql\b"], "gRPC": [r"\bgrpc\b"],
    "SQL": [r"\bsql\b(?!\s*server)"], "MySQL": [r"\bmysql\b"], "PostgreSQL": [r"\bpostgres(ql)?\b"], "Oracle": [r"\boracle\b"],
    "SQL Server": [r"\bsql\s*server\b"], "MongoDB": [r"\bmongo(db)?\b"], "Cassandra": [r"\bcassandra\b"], "DynamoDB": [r"\bdynamodb\b"],
    "NoSQL": [r"\bnosql\b"], "Redis": [r"\bredis\b"], "Elasticsearch": [r"\belastic\s*search\b"],
    "Apache Kafka": [r"\bkafka\b"], "RabbitMQ": [r"\brabbitmq\b"], "Event-Driven Architecture": [r"\bevent[\s-]*driven\b", r"\bevent\s*streaming\b"],
    "AWS": [r"\baws\b", r"\bamazon\s*web\s*services\b"], "Azure": [r"\bazure\b"], "GCP": [r"\bgcp\b", r"\bgoogle\s*cloud\b"],
    "Docker": [r"\bdocker\b"], "Kubernetes": [r"\bkubernetes\b", r"\bk8s\b"], "Jenkins": [r"\bjenkins\b"],
    "CI/CD": [r"\bci\s*/?\s*cd\b", r"\bcontinuous\s*(integration|delivery|deployment)\b"], "Git": [r"\bgit\b(?!hub|lab)"],
    "GitHub": [r"\bgithub\b"], "Maven": [r"\bmaven\b"], "Gradle": [r"\bgradle\b"], "Terraform": [r"\bterraform\b"],
    "React.js": [r"\breact(\.?js)?\b"], "Angular": [r"\bangular\b"], "Vue": [r"\bvue(\.?js)?\b"], "Node.js": [r"\bnode(\.?js)?\b"],
    "TypeScript": [r"\btypescript\b"], "JavaScript": [r"\bjavascript\b", r"\bes6\b"], "HTML5": [r"\bhtml5?\b"], "CSS3": [r"\bcss3?\b"],
    "Redux": [r"\bredux\b"], "Next.js": [r"\bnext\.?js\b"], "Full Stack": [r"\bfull[\s-]*stack\b"],
    "JUnit": [r"\bjunit\b"], "Mockito": [r"\bmockito\b"], "TDD": [r"\btdd\b", r"\btest[\s-]*driven\b"], "Unit Testing": [r"\bunit\s*test(ing|s)?\b"],
    "Swagger/OpenAPI": [r"\bswagger\b", r"\bopenapi\b"], "Postman": [r"\bpostman\b"],
    "OAuth 2.0": [r"\boauth\s*2?(\.0)?\b"], "JWT": [r"\bjwt\b"], "Keycloak": [r"\bkeycloak\b"], "Spring Security/Auth": [r"\bauthentication\b", r"\bauthorization\b"],
    "Generative AI": [r"\bgen(erative)?\s*ai\b"], "LLM": [r"\bllms?\b", r"\blarge\s*language\s*models?\b"], "RAG": [r"\brag\b", r"\bretrieval[\s-]*augmented\b"],
    "Vector Database": [r"\bvector\s*(db|database|store)s?\b", r"\bpgvector\b", r"\bembeddings?\b"], "Machine Learning": [r"\bmachine\s*learning\b", r"\bml\b"],
    "GitHub Copilot": [r"\bcopilot\b"], "AI Tools": [r"\bai[\s-]*(assisted|powered|coding)\s*(tools?|development)?\b"],
    "System Design": [r"\bsystem\s*design\b"], "Distributed Systems": [r"\bdistributed\s*systems?\b"], "Design Patterns": [r"\bdesign\s*patterns?\b"],
    "Data Structures and Algorithms": [r"\bdata\s*structures?\b", r"\balgorithms?\b", r"\bdsa\b"], "OOP": [r"\boops?\b", r"\bobject[\s-]*oriented\b"],
    "SOLID": [r"\bsolid\b"], "Agile/Scrum": [r"\bagile\b", r"\bscrum\b"], "Code Review": [r"\bcode\s*reviews?\b"],
    "Performance Tuning": [r"\bperformance\s*(tuning|optimi[sz]ation)\b"], "Scalability": [r"\bscalab(le|ility)\b"], "High Availability": [r"\bhigh\s*availability\b"],
    "Production Support": [r"\bproduction\s*support\b", r"\bon[\s-]*call\b", r"\bincident"], "Monitoring": [r"\bmonitoring\b", r"\bobservability\b", r"\bgrafana\b", r"\bprometheus\b", r"\bsplunk\b", r"\bdatadog\b"],
    "Linux": [r"\blinux\b", r"\bunix\b"], "Shell Scripting": [r"\bshell\s*script"], "Python": [r"\bpython\b"],
    "SaaS": [r"\bsaas\b"], "Fintech": [r"\bfintech\b", r"\bpayments?\b", r"\bbanking\b", r"\baccounting\b"],
    "Mentoring": [r"\bmentor(ing|ship)?\b"], "Leadership": [r"\bleadership\b", r"\blead(ing)?\s+(a\s+)?team\b"],
}

REQUIRED_HINTS = re.compile(r"(must[\s-]*have|required|requirements?|mandatory|essential|minimum\s+qualifications?|what\s+you.ll\s+need|you\s+have)", re.I)
PREFERRED_HINTS = re.compile(r"(nice[\s-]*to[\s-]*have|preferred|plus|bonus|good\s+to\s+have|desirable|advantage)", re.I)


def find_matches(text, table):
    """Return OrderedDict canonical -> {count, jd_spelling, required, preferred}."""
    out = OrderedDict()
    lines = text.splitlines()
    for canon, pats in table.items():
        count, spelling, req, pref = 0, None, False, False
        for pat in pats:
            rx = re.compile(pat, re.I)
            for i, line in enumerate(lines):
                for m in rx.finditer(line):
                    count += 1
                    spelling = spelling or m.group(0).strip()
                    ctx = " ".join(lines[max(0, i - 6): i + 1])  # section header context
                    if REQUIRED_HINTS.search(ctx):
                        req = True
                    if PREFERRED_HINTS.search(ctx) or PREFERRED_HINTS.search(line):
                        pref = True
        if count:
            out[canon] = {"count": count, "jd_spelling": spelling, "required": req and not pref, "preferred": pref}
    return out


# languages a Java backend resume rarely has; a role built on one of them (and not Java) is a knock-out
TECH.update({
    "Go": [r"\bgolang\b", r"(?-i:\bGo\b)(?![-\w])"], "C++": [r"\bc\+\+"], "C#": [r"\bc#"], ".NET": [r"\.net\b"],
    "Ruby": [r"\bruby\b"], "Rust": [r"\brust\b"], "Scala": [r"\bscala\b"], "Kotlin": [r"\bkotlin\b"], "PHP": [r"\bphp\b"],
})
LANGUAGES = {"Python", "Go", "C++", "C#", ".NET", "Ruby", "Rust", "Scala", "Kotlin", "PHP", "Node.js"}

# ---- shortlist score ----
EXP_RE = [  # "5+ years of experience", "3-5 yrs of hands-on experience", "Experience: 4+ years"
    re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b(?:\s+of)?(?:\s+[\w/+#.-]+){0,4}?\s+(?:experience|exp)\b", re.I),
    re.compile(r"\bexperience\b[^.\n]{0,25}?\b(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?(?:years?|yrs?)\b", re.I),
]
SENIOR = re.compile(r"\b(senior|sr\.?|iii|3)\b", re.I)
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def years_of_experience(resume, today):
    """Full-time months in resume.json (internships left out), in years."""
    months = 0
    for e in resume["experience"]:
        if re.search(r"\bintern", e["role"], re.I):
            continue
        m = re.match(r"(\w{3})\w* (\d{4})\s*-+\s*(?:present|(\w{3})\w* (\d{4}))", e["dates"], re.I)
        if not m:
            raise ValueError(f"resume.json: cannot read dates {e['dates']!r}")
        end = (today.year, today.month) if m.group(3) is None else (int(m.group(4)), MONTHS[m.group(3).lower()])
        months += (end[0] - int(m.group(2))) * 12 + end[1] - MONTHS[m.group(1).lower()]
    return round(months / 12, 1)


def resume_keywords(resume):
    """Canonical keywords the resume proves, matched with the same table as the job."""
    text = "\n".join(s for s in _strings(resume))
    return set(find_matches(text, TECH))


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def years_asked(text):
    asks = [int(m.group(1)) for rx in EXP_RE for m in rx.finditer(text) if int(m.group(1)) <= 20]
    return max(asks) if asks else None


def age_days(posted, today):
    """Career sites: "2026-12-14". Google Jobs: "5 hours ago", "a day ago", "3 days ago". Unknown: None."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", posted or ""):
        return (today - dt.date.fromisoformat(posted)).days
    if re.search(r"minute|hour", posted or "", re.I):
        return 0
    m = re.search(r"(\d+|an?)\s+days?\s+ago", posted or "", re.I)
    return (1 if m.group(1).lower() in ("a", "an") else int(m.group(1))) if m else None


def shortlist(job, have, years_mine, today):
    text = f"{job['title']}\n{job['description']}"
    kw = find_matches(text, TECH)
    # jd_keywords.py rule: marked required, or mentioned 2+ times and not marked preferred
    required = [k for k, v in kw.items() if v["required"] or (not v["preferred"] and v["count"] >= 2)]
    req_hit, all_hit = [k for k in required if k in have], [k for k in kw if k in have]
    all_cov = len(all_hit) / len(kw) if kw else 0.5          # no known skills in the text: neutral, not zero
    # few required keywords say little ("1/1" is not 100%): blend in overall coverage as 3 extra keywords' worth
    req_cov = (len(req_hit) + 3 * all_cov) / (len(required) + 3)
    asked = years_asked(text)

    knockouts = []
    if asked is not None and asked > years_mine + 2:
        knockouts.append(f"asks {asked}+ years, you have {years_mine}")
    langs = [k for k in required if k in LANGUAGES and k not in have]
    if langs and "Java" not in kw:
        knockouts.append(f"built on {', '.join(langs)}, not Java")

    exp = 100 if asked is None or asked <= years_mine else 70 if asked <= years_mine + 1 else 40 if asked <= years_mine + 2 else 0
    title = 60 if SENIOR.search(job["title"]) else 100
    age = age_days(job["posted"], today)
    fresh = 50 if age is None else 100 if age <= 2 else 50 if age <= 7 else 0
    score = round(55 * req_cov + 15 * all_cov + 0.15 * exp + 0.10 * title + 0.05 * fresh)
    if knockouts:
        score = min(score, 30)
    return {"score": score, "band": "Low" if knockouts or score < 55 else "High" if score >= 75 else "Medium",
            "knockouts": knockouts, "required": f"{len(req_hit)}/{len(required)}", "coverage": round(100 * all_cov),
            "missing": [k for k in required if k not in have], "years_asked": asked}


def summary(s):
    """One line for the email and the sheet."""
    parts = [f"{s['band']}", f"required skills {s['required']}", f"all skills {s['coverage']}%",
             f"asks {s['years_asked']}+ yrs" if s["years_asked"] is not None else "years not stated"]
    if s["missing"]:
        parts.append("missing: " + ", ".join(s["missing"]))
    if s["knockouts"]:
        parts.append("knock-out: " + "; ".join(s["knockouts"]))
    return " | ".join(parts)

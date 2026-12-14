"""Render resume.json to LaTeX/PDF, optionally applying validated per-job edits from Gemini.

Usage:
  python render.py resume.json out/Tawfeek_Khan_Resume            # base resume
  python render.py resume.json out/acme_123 edits.json            # tailored resume
"""
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

PREAMBLE = r"""\documentclass[10pt, letterpaper]{article}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[margin=0.4in, top=0.3in, bottom=0.3in]{geometry}
\usepackage{enumitem}
\usepackage{hyperref}
\usepackage{titlesec}
% ATS-friendly: proper glyph-to-unicode mapping for text extraction
\input{glyphtounicode}
\pdfgentounicode=1
\hypersetup{colorlinks=true, urlcolor=blue}
\pagestyle{empty}
\setlength{\parindent}{0pt}
\titleformat{\section}{\large\bfseries\raggedright}{}{0em}{}[\titlerule]
\titlespacing{\section}{0pt}{4pt}{3pt}
\newenvironment{items}{\begin{itemize}[leftmargin=0.2in, itemsep=2pt, parsep=0pt, topsep=3pt]}{\end{itemize}}
"""

_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
        "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def esc(s):
    # LLM output reaches LaTeX: escaping every special char also blocks \input/\write18 injection
    return "".join(_ESC.get(c, c) for c in s)


def numbers(s):
    return sorted(re.findall(r"\d+(?:\.\d+)?", s))


def apply_edits(resume, edits):
    """Apply Gemini edits, keeping only what cannot invent facts. Returns (resume, rejected)."""
    r, rejected = copy.deepcopy(resume), []
    if isinstance(edits.get("summary"), str) and numbers(edits["summary"]) == numbers(r["summary"]):
        r["summary"] = edits["summary"]
    elif "summary" in edits:
        rejected.append("summary")
    known = {i for g in r["skills"] for i in g["items"]}
    for g in r["skills"]:
        order = [i for i in edits.get("skills_order", {}).get(g["group"], []) if i in known and i in g["items"]]
        g["items"] = order + [i for i in g["items"] if i not in order]  # reorder only, never add
    for sec in r["experience"] + r["projects"]:
        by_id = {b["id"]: b for b in sec["bullets"]}
        for bid, text in edits.get("bullets", {}).items():
            if bid in by_id:
                if isinstance(text, str) and numbers(text) == numbers(by_id[bid]["text"]):
                    by_id[bid]["text"] = text
                else:
                    rejected.append(bid)
        order = [b for b in edits.get("bullet_order", []) if b in by_id]
        sec["bullets"] = [by_id[b] for b in order] + [b for b in sec["bullets"] if b["id"] not in order]
    return r, rejected


def bullets(bs):
    return "\\begin{items}\n" + "".join(f"  \\item {esc(b['text'])}\n" for b in bs) + "\\end{items}\n"


def to_latex(r):
    link = lambda c: f"\\href{{{c['url']}}}{{{esc(c['text'])}}}" if c.get("url") else esc(c["text"])
    out = [PREAMBLE, "\\begin{document}\n\\begin{center}\n",
           f"{{\\huge \\textbf{{{esc(r['name'])}}}}} \\\\[2pt]\n{{\\small {esc(r['title'])}}} \\\\[2pt]\n\\small\n",
           " \\textbar\\ ".join(link(c) for c in r["contact"]), "\n\\end{center}\n",
           f"\\section{{Summary}}\n{esc(r['summary'])}\n",
           "\\section{Technical Skills}\n\\begin{raggedright}\n",
           "".join(f"\\textbf{{{esc(g['group'])}:}} {esc(', '.join(g['items']))} \\\\\n" for g in r["skills"]),
           "\\end{raggedright}\n\\section{Work Experience}\n"]
    for i, e in enumerate(r["experience"]):
        out.append(("\\vspace{4pt}\n" if i else "") +
                   f"\\textbf{{{esc(e['org'])}}} \\\\\n\\textbf{{{esc(e['role'])}}} \\hfill \\textit{{{esc(e['dates'])}}}\n" +
                   bullets(e["bullets"]))
    out.append("\\section{Projects}\n")
    for p in r["projects"]:
        out.append(f"\\textbf{{{esc(p['name'])}}} \\hfill \\textit{{{esc(p['dates'])}}} \\\\\n"
                   f"\\textit{{Tech Stack: {esc(p['stack'])}}}\n" + bullets(p["bullets"]))
    ed = r["education"]
    out.append(f"\\section{{Education}}\n\\textbf{{{esc(ed['school'])}}} \\hfill \\textit{{{esc(ed['dates'])}}} \\\\\n"
               f"{esc(ed['degree'])} \\hfill {esc(ed['grade'])}\n\\section{{Certifications}}\n\\begin{{items}}\n" +
               "".join(f"  \\item {esc(c['name'])} \\hfill \\textit{{{esc(c['dates'])}}}\n" for c in r["certifications"]) +
               "\\end{items}\n\\end{document}\n")
    return "".join(out)


def compile_pdf(tex, stem):
    stem = Path(stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".tex").write_text(tex, encoding="utf-8")
    # -no-shell-escape: never run commands from the document
    res = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape",
                          stem.with_suffix(".tex").name],
                         cwd=stem.parent, capture_output=True, text=True)
    pages = re.search(r"Output written on .*?\((\d+) pages?", res.stdout.replace("\n", ""))
    if res.returncode or not pages:
        raise RuntimeError(f"pdflatex failed for {stem}:\n{res.stdout[-1500:]}")
    return int(pages.group(1))


def _self_check(resume):
    r, rej = apply_edits(resume, {
        "summary": "Invented 10+ years of experience.",            # numbers changed: rejected
        "skills_order": {"Languages": ["GraphQL", "Rust"]},         # Rust unknown: dropped
        "bullets": {"e1": "Cut API latency by 35% across 5+ features and 2 microservices in Java and Spring Boot."},
        "bullet_order": ["e5", "e1"],
    })
    assert rej == ["summary"] and r["summary"] == resume["summary"]
    assert r["skills"][0]["items"][0] == "GraphQL" and "Rust" not in r["skills"][0]["items"]
    assert [b["id"] for b in r["experience"][0]["bullets"]][:2] == ["e5", "e1"]
    assert esc(r"50% & \input{x}") == r"50\% \& \textbackslash{}input\{x\}"


if __name__ == "__main__":
    resume = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    _self_check(resume)
    rejected = []
    if len(sys.argv) > 3:
        resume, rejected = apply_edits(resume, json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")))
    n = compile_pdf(to_latex(resume), sys.argv[2])
    print(f"{sys.argv[2]}.pdf: {n} page(s); rejected edits: {rejected or 'none'}")
    if n != 1:
        sys.exit("resume is not one page")

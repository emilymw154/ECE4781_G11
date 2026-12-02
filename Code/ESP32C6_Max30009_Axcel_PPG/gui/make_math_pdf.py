"""
make_math_pdf.py - print every calculation in equations.EQ (the old Math tab)
as a typeset reference: formulas, variables, what each does, why, and which
plots use it.

    python make_math_pdf.py [OUT.pdf]

Writes OUT.tex and, if pdflatex is installed, OUT.pdf (default:
../docs/NeckBioZ_math_reference.pdf). The formulas are the same LaTeX strings
the GUI draws in its formula windows, so the PDF always matches the code.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from equations import EQ, PLOT_EQS  # noqa: E402

_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
        "<": r"$<$", ">": r"$>$", "·": r"$\cdot$"}

PLOT_NAMES = {
    "computed_r": "Computed: resistance R", "computed_x": "Computed: reactance X",
    "computed_z": "Computed: |Z| and phase", "computed_br": "Computed: breathing rate",
    "computed_posture": "Computed: sleep position", "computed_sweep": "Computed: latest sweep",
    "computed_nyquist": "Computed: Nyquist plot", "computed_ecw": "Computed: ECW index",
    "home_bioz": "Home: live BioZ", "home_hr": "Home: live heart rate",
    "raw_vitals": "Raw: PPG-derived estimates", "raw_motion": "Raw: motion RMS",
    "comp_resp": "Compensated 1: respiration", "comp_posture": "Compensated 2: impedance by position",
    "comp_hr": "Compensated 3: heart rate", "comp_spo2": "Compensated 3: SpO2",
    "comp_nfv": "Compensated 4: neck fluid volume", "comp_ecw": "Compensated 4: ECW index",
    "comp_events": "Compensated 5: breathing events", "comp_desat": "Compensated 5: desaturations",
    "cal_ppg": "Calibration: raw PPG",
}


def esc(text: str) -> str:
    return "".join(_ESC.get(c, c) for c in text)


def build_tex() -> str:
    out = [r"""\documentclass[10.5pt,a4paper]{article}
\usepackage[margin=2.1cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{lmodern}
\usepackage[T1]{fontenc}
\usepackage{booktabs,tabularx,array}
\usepackage{xcolor}
\usepackage[hidelinks]{hyperref}
\usepackage{titlesec}
\usepackage{enumitem}
\titleformat{\section}{\large\bfseries}{\thesection.}{0.6em}{}
\titlespacing*{\section}{0pt}{1.4ex}{0.6ex}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0.45ex}
\newcolumntype{Y}{>{\raggedright\arraybackslash}X}
\begin{document}
{\LARGE\bfseries NeckBioZ GUI: calculation reference}\\[0.4ex]
{\large Every calculation the GUI plots, as the code computes it}\\[0.3ex]
{\small\color{gray} Generated from \texttt{equations.py} on """ + date.today().isoformat() + r""". This replaces
the old Math tab; the same formulas open from the triangle bar beside each plot.}
\vspace{1ex}

\textbf{Limitations.} SpO\textsubscript{2}, breathing-event and fluid-volume values are research estimates from
an unvalidated neck sensor and are not clinically validated. The SpO\textsubscript{2} calibration fits only the
intercept (constant offset); the slope stays at the textbook value.

\tableofcontents
\vspace{1ex}
"""]
    for n, (key, e) in enumerate(EQ.items(), 1):
        out.append(r"\section{" + esc(e["title"]) + "}")
        out.append(r"\begin{gather*}")
        out.append(r"\\[0.6ex]".join(e["eqs"]))
        out.append(r"\end{gather*}")
        out.append(r"\begin{tabularx}{\linewidth}{@{}l Y >{\raggedright\arraybackslash}p{3.6cm}@{}}")
        out.append(r"\toprule \textbf{Symbol} & \textbf{Meaning} & \textbf{Value / units}\\ \midrule")
        for sym, meaning, val in e["vars"]:
            out.append(f"${sym}$ & {esc(meaning)} & {esc(val)}\\\\")
        out.append(r"\bottomrule\end{tabularx}\par\smallskip")
        if e.get("does"):
            out.append(r"\textbf{What it does.} " + esc(e["does"]) + "\n")
        out.append(r"\textbf{Why.} " + esc(e["why"]) + "\n")
        plots = [PLOT_NAMES.get(p, p) for p, keys in PLOT_EQS.items() if key in keys]
        out.append(r"{\small\color{gray} Code: \texttt{" + esc(e["src"]) + r"}\quad Used in: "
                   + esc(e["used"]) + (r"\quad Formula window on: " + esc("; ".join(plots)) if plots else "")
                   + "}\n")
    out.append(r"\end{document}")
    return "\n".join(out)


def main():
    pdf = sys.argv[1] if len(sys.argv) > 1 else os.path.normpath(
        os.path.join(HERE, "..", "docs", "NeckBioZ_math_reference.pdf"))
    os.makedirs(os.path.dirname(pdf), exist_ok=True)
    tex = os.path.splitext(pdf)[0] + ".tex"
    with open(tex, "w", encoding="utf-8") as f:
        f.write(build_tex())
    print("wrote", tex)
    if shutil.which("pdflatex"):
        d = os.path.dirname(tex)
        for _ in range(2):          # twice for the table of contents
            r = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", os.path.basename(tex)],
                               cwd=d, capture_output=True, text=True)
            if r.returncode:
                print(r.stdout[-3000:])
                sys.exit(1)
        for ext in (".aux", ".log", ".toc", ".out"):
            p = os.path.splitext(pdf)[0] + ext
            if os.path.exists(p):
                os.remove(p)
        print("wrote", pdf)
    else:
        print("pdflatex not found: compile the .tex with any LaTeX installation (or Overleaf)")


if __name__ == "__main__":
    main()

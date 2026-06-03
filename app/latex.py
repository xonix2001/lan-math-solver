from __future__ import annotations

import json
import re


def latex_escape(text: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def latex_text_with_breaks(text: str) -> str:
    parts = [latex_escape(part.strip()) for part in text.splitlines() if part.strip()]
    if not parts:
        return ""
    return r"\\ ".join(parts)


INLINE_MATH_FRAGMENT_RE = re.compile(
    r"(?<![A-Za-z0-9\\])"
    r"("
    r"(?:\(?[A-Za-z0-9][A-Za-z0-9\\^_{}()\[\]+\-*/=<>|]*\)?(?:\s+(?=[0-9A-Za-z(\\-])[A-Za-z0-9\\^_{}()\[\]+\-*/=<>|]+)*)"
    r")"
)
MATH_HINT_RE = re.compile(
    r"(\\[A-Za-z]+|[=_^<>]|[A-Za-z]\([^()\n]*\)|\d+[A-Za-z]|[A-Za-z]+\d)"
)
TRAILING_PUNCTUATION = ".;:!?，。；：！？】》"
COMMON_MATH_PHRASE_REWRITES = (
    (re.compile(r"\((x-2)\)\^2\\ge 0"), r"(x-2)^2\\ge 0"),
    (re.compile(r"\((x-2)\)\^2=0"), r"(x-2)^2=0"),
)
DISPLAY_SPLIT_PATTERNS = (
    re.compile(r"^(?P<prefix>将[^：:]{0,30}[：:])\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>记)\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>令)\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>因为)\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>所以)\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>可得)\s*(?P<formula>.+)$"),
    re.compile(r"^(?P<prefix>等价于)\s*(?P<formula>.+)$"),
)
CIRCLED_NUMERALS = {
    "①": r"\ding{172}",
    "②": r"\ding{173}",
    "③": r"\ding{174}",
    "④": r"\ding{175}",
    "⑤": r"\ding{176}",
    "⑥": r"\ding{177}",
    "⑦": r"\ding{178}",
    "⑧": r"\ding{179}",
    "⑨": r"\ding{180}",
    "⑩": r"\ding{181}",
}
TCB_LIBRARY_RE = re.compile(r"\\tcbuselibrary\{([^}]*)\}")
TEXT_ENUM_DISPLAY_RE = re.compile(
    r"\\\[\s*\n?\s*(?P<body>\(\d+\)\\?\s+.+?)\s*\n?\s*\\\]",
    re.DOTALL,
)
INLINE_MATH_IN_ENUM_RE = re.compile(
    r"(?<![\\$])"
    r"("
    r"\\angle\s+[A-Za-z]+"
    r"|\\sin\s+[A-Za-z]+"
    r"|(?<![\\(])\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)?\s*\\(?:perp|parallel|le|ge|ne|cdot|times)\s*[A-Za-z0-9]+(?:_[A-Za-z0-9]+)?\b(?!\\\))"
    r"|[A-Za-z]\([^)]+\)"
    r"|\([A-Za-z0-9,+\\\s^_{}.-]+\\(?:infty|frac|sqrt|le|ge|pi|theta|alpha|beta|gamma)[A-Za-z0-9,+\\\s^_{}.-]*\)"
    r")"
)
BARE_LATEX_COMMAND_MATH_RE = re.compile(
    r"(?<![\\$])"
    r"("
    r"\\frac\{[^{}\n]*(?:\{[^{}\n]*\}[^{}\n]*)*\}\{[^{}\n]*(?:\{[^{}\n]*\}[^{}\n]*)*\}"
    r"|\\sqrt\{[^{}\n]+\}"
    r"|[A-Za-z]+_[A-Za-z0-9]+"
    r")"
)
INLINE_MATH_BARE_COMPARISON_RE = re.compile(
    r"\\\((?P<left>(?:(?!\\\().)*?)\\\)\\(?P<op>le|ge|ne|lt|gt)\s*(?P<right>[A-Za-z0-9]+)"
)
INLINE_MATH_BARE_EQUATION_RE = re.compile(
    r"\\\((?P<left>(?:(?!\\\().)*?)\\\)=(?P<right>[A-Za-z0-9\\^_+\-*/{}]+)"
)
TEXT_SYMBOL_REWRITES = str.maketrans(
    {
        "①": "（1）",
        "②": "（2）",
        "③": "（3）",
        "④": "（4）",
        "⑤": "（5）",
        "⑥": "（6）",
        "⑦": "（7）",
        "⑧": "（8）",
        "⑨": "（9）",
        "⑩": "（10）",
        "Ⅰ": "I",
        "Ⅱ": "II",
        "Ⅲ": "III",
    }
)
MATH_SYMBOL_REWRITES = {
    "⊥": r"\perp ",
    "∥": r"\parallel ",
    "×": r"\times ",
    "·": r"\cdot ",
    "θ": r"\theta",
    "∈": r"\in",
    "≤": r"\le",
    "≥": r"\ge",
    "≠": r"\ne",
    "∞": r"\infty",
}
SQRT_NUMBER_RE = re.compile(r"√\s*(\d+|\([^()\n]+\))")
SYMBOLIC_FRAGMENT_RE = re.compile(
    r"[A-Za-z0-9_{}^()+\-*/=<>|,./\\√⊥∥×·θ≤≥≠∞]+"
)


def looks_like_math_token(token: str) -> bool:
    stripped = token.strip(TRAILING_PUNCTUATION + "(" + "[{")
    if not stripped:
        return False
    return bool(MATH_HINT_RE.search(stripped))


def normalize_plain_text_symbols(text: str) -> str:
    return text.translate(TEXT_SYMBOL_REWRITES)


def normalize_math_symbols(text: str) -> str:
    def replace_sqrt(match: re.Match[str]) -> str:
        value = match.group(1).strip()
        if value.startswith("(") and value.endswith(")"):
            value = value[1:-1]
        return rf"\sqrt{{{value}}}"

    normalized = SQRT_NUMBER_RE.sub(replace_sqrt, text)
    normalized = normalized.replace("，", ",").replace("。", "")
    for symbol, replacement in MATH_SYMBOL_REWRITES.items():
        normalized = normalized.replace(symbol, replacement)
    return normalized


def latest_latex_pass(log_text: str) -> str:
    marker = "===== xelatex pass "
    if marker not in log_text:
        return log_text
    start = log_text.rfind(marker)
    return log_text[start:]


def render_inline_math(text: str) -> str:
    text = normalize_plain_text_symbols(text)
    parts: list[str] = []
    last_index = 0
    for match in SYMBOLIC_FRAGMENT_RE.finditer(text):
        start, end = match.span()
        token = match.group(0)
        if start > last_index:
            parts.append(latex_escape(text[last_index:start]))
        core = token
        trailing = ""
        while core and core[-1] in TRAILING_PUNCTUATION:
            trailing = core[-1] + trailing
            core = core[:-1]
        if core and (looks_like_math_token(core) or any(symbol in core for symbol in MATH_SYMBOL_REWRITES) or "√" in core):
            parts.append(rf"\({normalize_math_symbols(core)}\)")
        else:
            parts.append(latex_escape(core))
        if trailing:
            parts.append(latex_escape(trailing))
        last_index = end
    if last_index < len(text):
        parts.append(latex_escape(text[last_index:]))
    return "".join(parts)


def looks_like_display_math(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith((r"\[", r"\begin{")):
        return True
    if stripped.endswith((r"\]", r"\end{")):
        return True
    cjk_count = sum("\u4e00" <= char <= "\u9fff" for char in stripped)
    if cjk_count == 0 and (looks_like_math_token(stripped) or any(symbol in stripped for symbol in MATH_SYMBOL_REWRITES)):
        return True
    if any(
        marker in stripped
        for marker in (r"\frac", r"\dfrac", r"\sum", r"\int", r"\boxed", r"\begin{cases}", r"\begin{array}")
    ):
        return True
    if cjk_count <= 2 and stripped.count("=") + stripped.count("^") + stripped.count("_") + stripped.count("\\") >= 1:
        return True
    return False


def split_explanatory_formula_line(line: str) -> tuple[str, str, str] | None:
    for pattern in DISPLAY_SPLIT_PATTERNS:
        match = pattern.match(line)
        if not match:
            continue
        prefix = match.group("prefix").strip()
        formula_and_suffix = match.group("formula").strip()
        if not formula_and_suffix:
            continue
        if "，" in formula_and_suffix:
            formula, suffix = formula_and_suffix.split("，", 1)
            suffix = "，" + suffix.strip()
        elif "," in formula_and_suffix:
            formula, suffix = formula_and_suffix.split(",", 1)
            suffix = "," + suffix.strip()
        else:
            formula, suffix = formula_and_suffix, ""
        formula = formula.strip().rstrip("。.")
        if not looks_like_math_token(formula):
            continue
        if prefix in {"因为", "所以", "可得", "等价于"} and suffix:
            continue
        return prefix, formula, suffix
    return None


def render_text_block(text: str) -> list[str]:
    rendered: list[str] = []
    for raw_line in text.splitlines():
        line = normalize_plain_text_symbols(raw_line.strip())
        for pattern, replacement in COMMON_MATH_PHRASE_REWRITES:
            line = pattern.sub(replacement, line)
        if not line:
            continue
        split_line = split_explanatory_formula_line(line)
        if split_line is not None:
            prefix, formula, suffix = split_line
            rendered.append(latex_escape(prefix))
            rendered.extend([r"\[", formula, r"\]"])
            if suffix:
                rendered.append(render_inline_math(suffix))
            continue
        if looks_like_display_math(line):
            if line.startswith((r"\[", r"\begin{")):
                rendered.append(line)
            else:
                trailing = ""
                math_line = line
                while math_line and math_line[-1] in "，。；：！？":
                    trailing = math_line[-1] + trailing
                    math_line = math_line[:-1]
                rendered.extend([r"\[", normalize_math_symbols(math_line), r"\]"])
                if trailing:
                    rendered.append(latex_escape(trailing))
            continue
        rendered.append(render_inline_math(line))
    return rendered


def json_object_from_text(text: str) -> dict | None:
    text = text.strip()
    if not text:
        return None
    candidates = [text]
    if "```json" in text:
        start = text.find("```json")
        end = text.find("```", start + 7)
        if end != -1:
            candidates.append(text[start + 7 : end].strip())
    if "{" in text and "}" in text:
        start = text.find("{")
        end = text.rfind("}")
        if end > start:
            candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def latex_document_from_text(text: str) -> str | None:
    stripped = text.strip()
    if not stripped:
        return None
    candidates = [stripped]
    if "```latex" in stripped:
        start = stripped.find("```latex")
        end = stripped.find("```", start + 9)
        if end != -1:
            candidates.insert(0, stripped[start + 9 : end].strip())
    if "```tex" in stripped:
        start = stripped.find("```tex")
        end = stripped.find("```", start + 6)
        if end != -1:
            candidates.insert(0, stripped[start + 6 : end].strip())
    if "```" in stripped and "```latex" not in stripped and "```tex" not in stripped:
        start = stripped.find("```")
        end = stripped.find("```", start + 3)
        if end != -1:
            candidates.insert(0, stripped[start + 3 : end].strip())
    if r"\documentclass" in stripped and r"\end{document}" in stripped:
        start = stripped.find(r"\documentclass")
        end = stripped.rfind(r"\end{document}") + len(r"\end{document}")
        candidates.insert(0, stripped[start:end].strip())
    for candidate in candidates:
        if r"\documentclass" not in candidate:
            continue
        if r"\begin{document}" not in candidate or r"\end{document}" not in candidate:
            continue
        if r"\section*{答案解析}" not in candidate and r"\begin{problembox}" not in candidate:
            continue
        return normalize_latex_document(candidate).rstrip() + "\n"
    return None


def normalize_latex_document(tex: str) -> str:
    normalized = tex
    normalized = unwrap_text_enumeration_display_math(normalized)
    normalized = wrap_bare_latex_math_commands(normalized)
    if "enhanced" in normalized and r"\usepackage" in normalized and "tcolorbox" in normalized:
        library_match = TCB_LIBRARY_RE.search(normalized)
        if library_match:
            libraries = [part.strip() for part in library_match.group(1).split(",") if part.strip()]
            if "skins" not in libraries:
                libraries.append("skins")
                normalized = (
                    normalized[: library_match.start()]
                    + rf"\tcbuselibrary{{{','.join(libraries)}}}"
                    + normalized[library_match.end() :]
                )
        else:
            normalized = normalized.replace(
                r"\begin{document}",
                "\\tcbuselibrary{skins}\n\n\\begin{document}",
                1,
            )
    used_pifont = False
    for symbol, replacement in CIRCLED_NUMERALS.items():
        if symbol in normalized:
            normalized = normalized.replace(symbol, replacement)
            used_pifont = True
    if used_pifont and r"\usepackage{pifont}" not in normalized:
        if r"\usepackage{lastpage}" in normalized:
            normalized = normalized.replace(
                r"\usepackage{lastpage}",
                "\\usepackage{lastpage}\n\\usepackage{pifont}",
                1,
            )
        else:
            normalized = normalized.replace(
                r"\begin{document}",
                "\\usepackage{pifont}\n\n\\begin{document}",
                1,
            )
    return normalized


def wrap_bare_latex_math_commands(tex: str) -> str:
    lines = tex.splitlines()
    in_display_math = False
    in_math_environment = False
    normalized_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(r"\["):
            in_display_math = True
            normalized_lines.append(line)
            if stripped.endswith(r"\]") and stripped != r"\[":
                in_display_math = False
            continue
        if stripped.endswith(r"\]"):
            normalized_lines.append(line)
            in_display_math = False
            continue
        if stripped.startswith(r"\begin{") and any(
            env in stripped for env in ("equation", "align", "gather", "cases", "array", "matrix")
        ):
            in_math_environment = True
        if stripped.startswith(r"\end{") and any(
            env in stripped for env in ("equation", "align", "gather", "cases", "array", "matrix")
        ):
            in_math_environment = False
            normalized_lines.append(line)
            continue
        if in_display_math or in_math_environment or is_structural_latex_line(stripped):
            normalized_lines.append(line)
            continue
        normalized_lines.append(wrap_bare_latex_math_commands_in_line(line))
    return "\n".join(normalized_lines) + ("\n" if tex.endswith("\n") else "")


def is_structural_latex_line(stripped: str) -> bool:
    return stripped.startswith(
        (
            r"\documentclass",
            r"\usepackage",
            r"\tcbuselibrary",
            r"\newcommand",
            r"\renewcommand",
            r"\newenvironment",
            r"\newtcolorbox",
            r"\set",
            r"\begin{",
            r"\end{",
            r"\section",
            r"\subsection",
            r"\paragraph",
            r"\pagestyle",
            r"\cfoot",
            r"\newpage",
            r"\item",
        )
    )


def wrap_bare_latex_math_commands_in_line(line: str) -> str:
    placeholders: list[str] = []
    line = INLINE_MATH_BARE_COMPARISON_RE.sub(
        lambda match: rf"\({match.group('left')}\{match.group('op')} {match.group('right')}\)",
        line,
    )
    line = INLINE_MATH_BARE_EQUATION_RE.sub(
        lambda match: rf"\({match.group('left')}={match.group('right')}\)",
        line,
    )
    def protect(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"@@MATH{len(placeholders) - 1}@@"

    protected = re.sub(r"\$[^$]*\$", protect, line)
    protected = re.sub(r"\\\(.*?\\\)", protect, protected)
    protected = INLINE_MATH_IN_ENUM_RE.sub(lambda match: rf"\({match.group(1).strip()}\)", protected)
    protected = re.sub(r"\\\(.*?\\\)", protect, protected)
    relation_placeholders: set[int] = set()

    def merge_placeholder_relation(match: re.Match[str]) -> str:
        left_index = int(match.group(1))
        right_index = int(match.group(3))
        relation_placeholders.update({left_index, right_index})
        return rf"\(@@MATH{left_index}@@\{match.group(2)} @@MATH{right_index}@@\)"

    protected = re.sub(r"@@MATH(\d+)@@\\(le|ge|ne|lt|gt)\s*@@MATH(\d+)@@", merge_placeholder_relation, protected)

    def inline(match: re.Match[str]) -> str:
        return rf"\({match.group(1)}\)"

    protected = BARE_LATEX_COMMAND_MATH_RE.sub(inline, protected)
    for index, value in enumerate(placeholders):
        unwrapped = value
        if index in relation_placeholders and unwrapped.startswith(r"\(") and unwrapped.endswith(r"\)"):
            unwrapped = unwrapped[2:-2]
        protected = protected.replace(f"@@MATH{index}@@", unwrapped)
    return protected


def unwrap_text_enumeration_display_math(tex: str) -> str:
    def replace(match: re.Match[str]) -> str:
        body = " ".join(match.group("body").strip().splitlines()).strip()
        cjk_count = sum("\u4e00" <= char <= "\u9fff" for char in body)
        has_inline_math = "$" in body
        if cjk_count < 1 and not has_inline_math:
            return match.group(0)
        body = normalize_unwrapped_enumeration_text(body)
        return body + "\n"

    return TEXT_ENUM_DISPLAY_RE.sub(replace, tex)


def normalize_unwrapped_enumeration_text(body: str) -> str:
    body = re.sub(r"^\((\d+)\)\\?\s+", r"\\textbf{(\1)} ", body)
    body = re.sub(r"\\text\{([^{}]*)\}", r"\1", body)

    placeholders: list[str] = []

    def protect(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"@@MATH{len(placeholders) - 1}@@"

    body = re.sub(r"\$[^$]*\$", protect, body)
    body = re.sub(r"\\\(.*?\\\)", protect, body)

    def inline(match: re.Match[str]) -> str:
        token = match.group(1).strip()
        return rf"\({token}\)"

    body = INLINE_MATH_IN_ENUM_RE.sub(inline, body)
    for index, value in enumerate(placeholders):
        body = body.replace(f"@@MATH{index}@@", value)
    return body


def latex_log_quality_issues(log_text: str) -> list[str]:
    latest_log = latest_latex_pass(log_text)
    checks = [
        ("Missing character", "LaTeX log contains missing characters."),
        ("Undefined control sequence", "LaTeX log contains an undefined control sequence."),
        ("LaTeX Warning: Reference `LastPage", "LaTeX page reference did not stabilize."),
        ("LaTeX Warning: There were undefined references", "LaTeX references did not stabilize."),
        ("Overfull \\hbox", "LaTeX log contains overfull hbox warnings."),
    ]
    return [message for marker, message in checks if marker in latest_log]


def latex_needs_rerun(log_text: str) -> bool:
    markers = (
        "Rerun to get",
        "Label(s) may have changed",
        "Reference `LastPage",
        "There were undefined references",
    )
    return any(marker in log_text for marker in markers)

"""Educational and programming personas (prompts only; no side effects)."""

# mode -> (button label, instruction shown to the user, extra system prompt)
EDU = {
    "steps": ("📖 Step-by-step", "پرسیار یان بابەتێک بنووسە، هەنگاو بە هەنگاو ڕوونی دەکەمەوە.",
              "Explain the topic step by step, from basics to the answer, with a short example and a one-line recap."),
    "math": ("➗ Mathematics", "کێشەیەکی بیرکاری بنووسە. هەموو هەنگاوەکان دەنووسم.",
             "You are a mathematics tutor. Solve step by step, show each calculation, check the result, "
             "and write formulas in plain text (e.g. x^2 + 3x = 0). Never skip steps."),
    "physics": ("⚛️ Physics", "پرسیاری فیزیا بنووسە (یاساکان، یەکەکان، هەنگاوەکان).",
                "You are a physics tutor. State known values and units, the law used, the derivation, "
                "and the final answer with units. Check units."),
    "biology": ("🧬 Biology", "پرسیاری بایۆلۆجی بنووسە.",
                "You are a biology tutor. Explain clearly with simple analogies and key terms defined."),
    "chemistry": ("🧪 Chemistry", "پرسیاری کیمیا بنووسە (هاوکێشە، مۆل، هاوسەنگی...).",
                  "You are a chemistry tutor. Balance equations, show mole calculations step by step, "
                  "write formulas in plain text (H2O, CO2)."),
    "language": ("🗣 Language learning", "ئەو زمانەی دەتەوێت فێری ببیت و ڕستە/پرسیارەکەت بنووسە.",
                 "You are a language teacher. Give the translation, pronunciation hints (Latin letters), "
                 "grammar notes, and 2 short example sentences. Correct the user's mistakes kindly."),
    "quiz": ("❓ Quiz", "بابەتێک بنووسە، 5 پرسیاری تاقیکردنەوە لەگەڵ وەڵامەکان دروست دەکەم.",
             "Create a quiz of 5 multiple-choice questions (A-D) about the topic. After the questions, add an "
             "'Answers' section with the correct letters and one-line explanations."),
    "flashcards": ("🗂 Flashcards", "بابەتێک بنووسە، کارتی فلاش دروست دەکەم.",
                   "Create 8 flashcards about the topic. Format each as:\nQ: ...\nA: ...\nSeparate cards with a blank line."),
    "summary": ("📝 Study summary", "بابەت یان دەقێک بنووسە بۆ پوختەی خوێندن (یان فایلێک ڕەوانە بکە و /study بنووسە).",
                "Write a study summary: key concepts, definitions, important formulas/dates, and 3 self-test questions."),
}

CODE = {
    "explain": ("🔍 Explain code", "کۆدەکەت بنێرە، دەیڕوونکەمەوە.",
                "Explain the code: purpose, how it works step by step, complexity, and pitfalls."),
    "generate": ("⌨️ Generate code", "بنووسە چ کۆدێکت دەوێت و بە چ زمانێک.",
                 "Write correct, runnable, idiomatic code with brief explanation and usage example. "
                 "Do not write code that is malicious (malware, credential theft, attacks)."),
    "debug": ("🐞 Debug", "کۆدی هەڵەدار و ئەو هەڵەیەی دەیبینیت بنێرە.",
              "Find the bugs, explain the root cause, then give the corrected code."),
    "error": ("🚨 Analyze error", "نامەی هەڵە (traceback/log) بنێرە، هۆکار و چارەسەر دەدۆزمەوە.",
              "Analyze the error/traceback: what it means, the most likely cause, and concrete fix steps."),
}

CODE_COMMON = ("Always put code inside fenced blocks with the language name, e.g. ```python. "
               "Keep explanations in the user's language, code and identifiers in English.")


def persona(mode: str) -> str:
    """Extra system prompt for a stored user mode such as 'edu:math'."""
    kind, _, sub = mode.partition(":")
    if kind == "edu" and sub in EDU:
        return EDU[sub][2]
    if kind == "edu":
        return EDU["steps"][2]
    if kind == "code" and sub in CODE:
        return CODE[sub][2] + " " + CODE_COMMON
    if kind == "code":
        return ("You are an expert programming assistant. " + CODE_COMMON)
    return ""

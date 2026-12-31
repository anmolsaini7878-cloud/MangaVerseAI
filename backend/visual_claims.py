"""Feelings and faces a narration may only tell when the picture shows them.

Why (24 Dec, real answer): "with a careless smile" was told about picture 24,
where only the jaw and an open mouth are drawn. The words came from the story so
far ("smirks", "unbothered") and from an instruction to say HOW lines are said.

Gemini therefore writes down first what is drawn ("seen": face and body of each
person, in plain English) and tells the story from that. Here every feeling,
look or motive in the narrator's own sentences is compared with those notes and
with the lines spoken in the same picture. What nothing supports is taken out
where the sentence stays whole without it; otherwise it stays and is marked.
Quoted lines are never touched. Added is only what the notes themselves say
("the hand he holds", where they say he holds somebody's wrist).

25 Dec: a mark did not keep "शांत भाव से" from being spoken. The order is now:
cut out the words; else the clause; else a short sentence that says little else.
Each result is compared again. What still cannot be cut without breaking the
sentence, or without losing visible things told with it, stays and is marked.

What this cannot do: look at the picture. If the note itself is wrong, or an
invented action uses ordinary words, it is not noticed. Hindi/Hinglish and
English narration only.
"""
from __future__ import annotations

import re
from typing import Any

LANGS = {"hi", "en"}
W = r"(?<![\w\u0900-\u097f])"      # start / end of a word, Devanagari signs included
E = r"(?![\w\u0900-\u097f])"

# kind -> (words that claim it, notes that show it, spoken lines that show it)
KINDS: dict[str, tuple[str, str, str]] = {
    "smile": (r"मुस्क\S*|हँस\S*|हंस(?:ी|ता|ते|ती|कर)\S*|smil\w*|smirk\w*|grin(?:s|ned|ning)?|laugh\w*|chuckl\w*",
              r"smil|smirk|grin|laugh|(?:corners?|lips?) (?:\w+ ){0,3}(?:up|raised|curled)", r"\bha+(?:ha)+\b|\bhe+h(?:e+h)*\b|हाहा|हेहे"),
    "fear": (r"डर(?!ाम)\S*|(?:ख़ौफ़|खौफ)(?!नाक|़?नाक)\S*|सहम\S*|भयभीत|घबरा\S*|दहशत\S*|fear\w*|afraid|scared|terrif\w*|frighten\w*|panic\w*|nervous\w*",
             r"fear|afraid|scared|terrif|trembl|shak(?:es|ing)|cower|shrink|flinch|pale|recoil", r"scared|afraid|help me|spare me|डर|बचाओ"),
    "sadness": (r"दुखी|उदास\S*|मायूस\S*|आँसू|आंसू|sad(?:ly|ness)?|tears?|tearful\w*|sorrow\w*|gloomy|gloomily|disappoint\w*",
                r"tear|cry|weep|sob|mouth (?:\w+ ){0,3}(?:down|turned down)|sad", r"\bsob\b|\bsniff|sorry to hear"),
    "anger": (r"गुस्स\S*|ग़ुस्स\S*|क्रोध\S*|आगबबूला|तिलमिला\S*|भड़क\S*|लाल-पीला|angr\w*|furious\w*|enraged|rage|raging|fuming",
              r"brows? (?:\w+ ){0,3}(?:lower|drawn|down|knit|furrow)|furrow|frown|scowl|glar|teeth|clench|shout|scream|yell|snarl|angr|furious",
              r"bastard|damn|how dare|shut up|कमीन|कुत्त"),
    "surprise": (r"हैरान\S*|चौंक\S*|चौंके\S*|हक्का-?\s?बक्का|दंग|अवाक\S*|सन्न|shock\w*|surpris\w*|stunn?\w*|astonished|astonishment|startl\w*|amazed?\w*",
                 r"eyes? (?:\w+ ){0,3}(?:wide|round|staring)|wide(?:-| )eye|wide open|staring|shock|surpris|startl|sweat|pupils? (?:\w+ ){0,3}(?:small|tiny)",
                 r"\?!|!\?|\bhuh\b|\bwhat\b|\beh\b|\bwait\b|क्या\?!"),
    "pain": (r"दर्द\S*|तड़प\S*|कराह\S*|pain(?:s|ed|ful|fully)?|agony|groan\w*|ache\w*|wince\w*",
             r"pain|grimac|winc|eyes? (?:\w+ ){0,3}(?:shut|squeezed)|injur|wound|blood|bleed", r"\bow+\b|ouch|hurts?\b|\bga+h\b|\ba+(?:r+)?gh\b|दर्द"),
    "calm": (r"शांत(?!\S*\s+(?:गलिय|रात|शहर|माहौल|जगह|सड़क|गली|कमर|नज़ार|नजार|इलाक|समुद्र|पानी|जंगल|वातावरण|दिन|शाम|सुबह|घर))\S*|इत्मीनान\S*|calm\w*|composed|unfazed",
             r"calm|relaxed|mouth (?:\w+ ){0,2}closed|closed mouth|lips? (?:\w+ ){0,2}closed|expressionless|neutral|(?:stands?|standing|sits?|stays?) (?:\w+ ){0,2}still", r"(?!)"),
    # Never drawn: known only when the person says so in this picture.
    "inner": (r"संतोष\S*|संतुष्ट\S*|राहत\S*|गर्व\S*|आत्मविश्वास\S*|बेपरवा\S*|बेफ़?िक्र\S*|बेफिक्र\S*|लापरवा\S*|झिझक\S*|हिचक\S*|जलन(?!े)\S*|पछता\S*|"
              r"satisf\w*|reliev\w*|relief|proud\w*|pride|confiden\w*|careless\w*|carefree|unbothered|nonchalan\w*|hesitat\w*|jealous\w*|guilt\w*|regret\w*",
              r"(?!)", r"(?!)"),
}
# How something is said or done (24 Dec, real answers: "चिल्लाता है" for a line in an
# ordinary bubble, "आसानी से", "तंज कसती हुई आवाज़", a voice "पीछे से").
KINDS["shout"] = (r"चिल्ला(?:त|कर|ते|उठ)?\S*|चीख\S*|shout\w*|yell\w*|scream\w*",
                  r"yell|shout|scream|roar|mouth[^;.]*(?:wide|fully)|wide[- ]open mouth|cry|crie", r"!|！")
KINDS["taunt"] = (r"(?:तंज|व्यंग्य)(?:\s+(?:कस|मार)\S*)?|(?:ताना|ताने)\s+(?:कस|मार)\S*|mocking(?:ly)?|taunt\w*|sarcastic\w*",
                  r"smirk|sneer|mock|taunt|grin|sarcas", r"(?!)")
KINDS["ease"] = (r"(?<!इतनी )(?<!कितनी )आसानी\s+से|सहजता\s+से|effortlessly|easily|with ease", r"easil|effortless|with ease|casual", r"आसान|\beas(?:y|ily)\b")
KINDS["from behind"] = (r"पीछे\s+से(?=\s+(?:एक\s+|किसी\s+(?:की\s+)?)?आवाज़?)|from behind(?=[^.]*\bvoice)|(?<=voice )from behind",
                        r"behind|back turned|over (?:the |his |her |their )?shoulder", r"behind|पीछे")
KINDS["serious"] = (r"गंभीर(?=\s+(?:चेहर|नज़र|नजर|आवाज|लहज|भाव|अंदाज|स्वर|मुद्रा|हो))|गंभीरता|serious(?:ly)?(?= (?:face|expression|look|tone|voice))|solemn(?:ly)?",
                    r"serious|stern|solemn|frown|glar|brows? (?:\w+ ){0,3}(?:lower|drawn|down|knit|furrow)|furrow|neutral|expressionless|mouth (?:\w+ ){0,2}closed|closed mouth", r"(?!)")
WORDING = ("shout", "taunt", "ease", "from behind")

_KIND_RE = {k: (re.compile(f"{W}(?:{c}){E}", re.I), re.compile(s, re.I), re.compile(d, re.I)) for k, (c, s, d) in KINDS.items()}
# A motive or a knowledge nobody can see: "as if he had expected the blow".
_GUESS = re.compile(
    rf"[,،]?\s*{W}(?:जैसे|मानो)(?!\s*ही{E})(?!-)\s[^।.!?\"“”]*?(?:अंदाज़ा|अंदाज़|अंदाजा|पता|मालूम|उम्मीद|इरादा|इरादे|यक़ीन|यकीन|भरोसा|महसूस|इंतज़ार|इंतजार|परवाह|फ़र्क|फर्क)[^।.!?\"“”]*"
    rf"|,?\s*{W}as (?:if|though)\s[^.!?\"“”]*?(?:expect|knew|known|know|want|plan|feel|felt|wait|care|bother|hop)[^.!?\"“”]*", re.I)
_NEGATED = re.compile(r"\b(?:no|not|never|without|nor|hidden|cannot|can't|isn't|unclear)\b[^,;.]*", re.I)

_ADJ = r"(?:(?:एक|बड़े|बड़ी|पूरे|पूरी|बिल्कुल|एकदम|थोड़ा|थोड़ी|थोड़े|काफ़ी|काफी|बेहद|बहुत|हल्की|हल्के|हल्का|हल्की-सी|हल्की\s+सी|अजीब|गहरी|गहरे|मन\s+ही\s+मन)\s+)*"
_QUAL = r"(?:\S+\s+){0,2}?"


_FEELS = r"(?:मुस्क|हँस|हंस|डर|सहम|घबरा|चौंक|भड़क|तिलमिला|झिझक|हिचक|कराह|तड़प)"  # "चौंककर", "घबराकर"


def _manner(kind: str) -> list[re.Pattern[str]]:
    """Ways to say it that can be left out: the sentence around stays whole."""
    c = KINDS[kind][0]
    out = [
        rf"{W}(?:(?:उसके|अपने|उनके)\s+)?(?:चेहरे|होंठों|होठों)\s+पर\s+{_QUAL}(?:{c})\s+(?:के\s+साथ|लिए|लिये|लाते\s+हुए){E}\s*",
        rf"{W}एक\s+{_QUAL}(?:{c})\s+के\s+साथ{E}\s*",
        rf"{W}(?:(?:अपने|अपनी|उसके|उनके)\s+)?{_ADJ}(?:{c})\s+(?:चेहरे|नज़रों|नजरों|नज़र|नजर|आँखों|आंखों|निगाहों)\s+(?:से|के\s+साथ){E}\s*",
        rf"{W}(?:बिना\s+)?(?:किसी\s+)(?:{c})\s+के{E}\s*",
        rf"{W}बिना\s+(?:{c}){E}\s*(?:के\s+)?",
        rf"{W}{_ADJ}(?:{c})\s+(?:के\s+साथ|से|में)(?:\s+भरकर|\s+भरे)?(?=\s+(?!भर|आ\s|आकर|रह|है|था|हो)){E}\s*",
        rf"{W}{_ADJ}(?:{c})\s+(?:होकर|होते\s+हुए|हुए|हुआ){E}\s*",
        rf"{W}{_ADJ}(?:{c})(?:\s+(?:और|सा|सी|से)\s+\S+)?\s+(?:भाव|अंदाज़|अंदाज|ढंग|तरीक़े|तरीके|आवाज़|आवाज|लहजे|स्वर|मुद्रा)\s+(?:के\s+साथ|से|में){E}\s*",
        rf"{W}{_ADJ}(?:{c})\s+में\s+आकर{E}\s*",
        rf"{W}(?:(?:ज़ोर-ज़ोर|जोर-जोर|ज़ोर|जोर)\s+से\s+)?{_ADJ}(?={_FEELS})(?:{c})(?<=कर){E}\s*",
        rf"{W}{_ADJ}(?:{c})\s+(?=(?:खड़|बैठ|लेट)\S*\s)",
        rf"{W}(?:an? )?(?:{c}) (?=(?-i:[A-Z][a-z]+) (?:\w+s|\w+ed)\b)",
        rf",?\s*{W}with (?:an? |his |her |their )?(?:[\w-]+ ){{0,2}}?(?:{c})(?: on (?:his|her|their) face)?{E}(?=\s*[,.!]|\s+(?:he|she|they|as|and|on)\b)",
        rf",?\s*{W}in (?:[\w-]+ )?(?:{c}){E}(?=\s*(?:[,.!;:]|$)|\s+(?:and|as|while|at|when|before)\b)",
        rf"(?<=\bin ){W}(?:{c}) (?=[a-z]+)",
    ]
    if kind == "calm":
        out.insert(0, rf"{W}{_ADJ}शांत\s+(?:आवाज़|आवाज|लहजे|स्वर)\s+में{E}\s*")
    if kind != "smile":
        out.append(rf"\s+{W}(?=(?:{c}){E})\w+ly{E}")
    return [re.compile(x, re.I) for x in out]


_MANNER = {k: _manner(k) for k in KINDS}
_MANNER["taunt"] = [re.compile(x, re.I) for x in (
    rf"{W}(?:तंज|ताना|ताने|व्यंग्य)\s+(?:कस|मार)(?:ता|ती|ते)\s+(?:हुआ|हुई|हुए){E}\s*", rf"{W}(?:तंज|ताना|ताने|व्यंग्य)\s+(?:कस|मार)कर{E}\s*",
    rf"\s+{W}(?:mockingly|tauntingly|sarcastically){E}", rf"{W}(?:mocking|taunting|sarcastic)\s+(?=voice|tone)")]
_MANNER["ease"] = [re.compile(x, re.I) for x in (
    rf"{W}(?:(?:बड़ी|बेहद|बहुत|काफ़ी|काफी|पूरी)\s+(?:ही\s+)?)?(?:आसानी|सहजता)\s+से{E}\s*", rf"\s*{W}(?:effortlessly|easily|with ease){E}")]
_MANNER["from behind"] = [re.compile(x, re.I) for x in (rf"{W}पीछे\s+से\s+", rf"\s*{W}from behind{E}")]
# Shouting becomes saying: the line itself stays, only its loudness was invented.
_SAYS = [(re.compile(rf"{W}(?:चिल्ला|चीख)(?:कर|ते\s+हुए)\s+(?=कह|पूछ|बोल)"), ""),
         (re.compile(rf"{W}(?:चिल्ला|चीख)त(ा|ी|े)(?=\s+(?:है|हैं)\s*[,:]?\s*$)"), r"कहत\1"),
         (re.compile(rf"{W}(?:चिल्ला|चीख)\s+उठत(ा|ी|े)(?=\s+(?:है|हैं)\s*[,:]?\s*$)"), r"कह उठत\1"),
         (re.compile(r"\b(?:shouts|yells|screams)(?=\s*[,:]\s*$)", re.I), "says")]
_PAIR = r"(?:{c})\s+और\s+(?=\S+\s+(?:से|में|के))|\s+और\s+(?:{c})(?=\s+(?:से|में|के))|(?:{c}) and (?=\w+(?:ed|ly|ful|ous)\b)|\s+and (?:{c})"
_ANY = re.compile("(?:" + "|".join(v[0] for v in KINDS.values()) + r")\s*$", re.I)
_PAIRS = {k: re.compile(_PAIR.format(c=v[0]), re.I) for k, v in KINDS.items()}


_ONLY_A_FEELING = re.compile(
    rf"(?:चेहर|आँख|आंख|होंठ|होठ).*(?:भर|छा|आ|झलक|दिख|तैर|फैल|खिल|उभर)\S*\s+(?:\S+\s+)?(?:है|हैं)|{W}(?:रह|हो|पड़|उठ)\s*(?:जाता|जाती|जाते|उठता|उठती|उठते)\s+(?:है|हैं)"
    rf"|^\s*[A-Z](?:\S+\s+){{0,3}}\S*\s*(?:looks?|feels?|seems?|appears?|is|are)\s+(?:\w+\s+){{0,2}}\w+[.!]", re.I)


def notes_of(data: dict[str, Any]) -> list[str]:
    """What Gemini noted as drawn, without what it noted as absent."""
    out = []
    for x in data.get("seen") or []:
        t = " ; ".join(str(v) for k, v in x.items() if k in ("face", "body", "does") and v) if isinstance(x, dict) else str(x or "")
        t = _NEGATED.sub(" ", t).strip(" ;,.")
        if t:
            out.append(t)
    return out


def _said(data: dict[str, Any]) -> str:
    return "\n".join(f"{d.get('text') or ''}\n{d.get('translation') or ''}" for d in data.get("dialogue") or []
                     if isinstance(d, dict) and str(d.get("type") or "") != "sfx")


def _told(data: dict[str, Any]) -> str:
    """Captions and thoughts: a feeling the page itself puts into words is a fact."""
    return "\n".join(f"{d.get('text') or ''}\n{d.get('translation') or ''}" for d in data.get("dialogue") or []
                     if isinstance(d, dict) and str(d.get("type") or "") in ("narration", "thought"))


def _printed(words: str, *page: str) -> bool:
    """Does a line of the page say this itself (small wording changes allowed)?"""
    from .spoken_text import _covered, _index

    key = _index(words)[0]
    return any(_covered(key, _index(line)[0]) for t in page for line in t.split("\n") if line.strip())


def _unsupported(text: str, seen: str, said: str, told: str, has_notes: bool) -> list[tuple[str, int, int]]:
    # A guess the page itself prints is the story's own (26 Dec: a novel's "As if affirming my
    # guess, ... swords began appearing" was cut out, and with it the turn of the scene).
    out = [("guess", m.start(), m.end()) for m in _GUESS.finditer(text) if not _printed(m.group(0), told, said)]
    for kind, (claim, shown, spoken) in _KIND_RE.items():
        for m in claim.finditer(text):
            if claim.search(told) or shown.search(seen) or spoken.search(said):
                continue
            if kind == "shout" and not said.strip():
                continue  # nobody speaks here: "a scream" is an event, not how a line is said
            if not has_notes and kind not in ("smile", "inner"):
                continue  # nothing to compare with: no verdict
            out.append((kind, m.start(), m.end()))
    return out


def _tidy(t: str) -> str:
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\s+([,।.!?])", r"\1", t)
    return re.sub(r"([,।])\s*(?=[,।])", "", t)


def _whole(part: str) -> bool:
    """Still a sentence: something is left that does not start in the middle."""
    x = part.strip(" ,।.!?")
    return bool(x) and not re.match(r"(?:और|and|के|से|में|पर)(?:\s|$)", x, re.I)


def _repair(text: str, kind: str, at: int, end: int, drop: bool) -> str | None:
    """``text`` without this claim, or None when it cannot be cut out cleanly."""
    if kind == "guess":
        new = text[:at] + text[end:]
        return _tidy(new) if _whole(new) else None
    if kind == "shout":
        for rx, say in _SAYS:
            m = rx.search(text, max(0, at - 1))
            if m and m.start() <= at < m.end():
                return _tidy(text[:m.start()] + m.expand(say) + text[m.end():])
        return None
    for rx in (_PAIRS[kind], *_MANNER[kind]):
        for m in rx.finditer(text):
            if m.start() <= at and end <= m.end() + 1 and m.end() > at:
                joined = re.match(r"\s*(?:और|and)\s", m.group(), re.I)
                before = re.sub(r"\s*(?:और|and)\s*$", "", text[:m.start()], flags=re.I)
                if joined and not _ANY.search(text[:m.start()]):
                    continue  # "holds on AND calmly says": the "and" joins two actions
                if not joined and before != text[:m.start()].rstrip() and _ANY.search(before):
                    continue  # "with shock and fear": the pair above is the one to cut
                new = text[:m.start()] + (" " if m.start() and text[m.start() - 1] != " " and m.end() < len(text) and text[m.end()] not in " ,.।!?" else "") + text[m.end():]
                # (a part after a quoted line may have begun with "and" before, too)
                whole = _whole(new) or (m.start() > 0 and not _whole(text) and len(new.split()) >= 3)
                if whole and new.strip() != text.strip():
                    return _tidy(new)
    if not drop:
        return None
    new = _drop_clause(text, at, end)
    if new is not None:
        return new
    # A short sentence that says nothing else ("Fear fills his face.").
    ends = [0, *(m.end() for m in re.finditer(r"[।.!?](?:\s+|$)", text))]
    for a, z in zip(ends, ends[1:]):
        if a <= at < z and len(text[a:z].split()) <= (11 if re.search("चेहर|मुस्क", text[a:z]) else 9) and _ONLY_A_FEELING.search(text[a:z]) and (text[:a] + text[z:]).strip():
            return _tidy(text[:a] + text[z:])
    return None


_FINITE = r"(?:है|हैं|था|थी|थे|हूँ|गा|गी|गे)"
_CLAUSES = re.compile(rf"\s*[,،—]\s*(?:(?:और|जबकि|लेकिन|मगर|while|and|but)\s+)?|(?<=है|था|थी|थे)\s+(?:और|जबकि|लेकिन|मगर)\s+|(?<=हैं)\s+(?:और|जबकि|लेकिन|मगर)\s+")
_OWN_EN = re.compile(r"(?:an?|his|her|their|the|completely|utterly|clearly|visibly|entirely|seemingly|while)\s", re.I)


def _drop_clause(text: str, at: int, end: int) -> str | None:
    """Leave out the clause that holds the claim: only a short one after the
    first, only when it tells of a face or a feeling and nothing else, and only
    when what stays is a finished sentence."""
    ends = [0, *(m.end() for m in re.finditer(r"[।.!?](?:\s+|$)", text))]
    for a, z in zip(ends, ends[1:]):
        if not a <= at < z:
            continue
        s = text[a:z]
        stop = re.search(r"[।.!?]\s*$", s)
        cuts = [(m.start(), m.end()) for m in _CLAUSES.finditer(s)]
        for i, (x, y) in enumerate(cuts):
            to = cuts[i + 1][0] if i + 1 < len(cuts) else stop.start() if stop else len(s)
            if not (y <= at - a and end - a <= to):
                continue
            clause, last = s[y:to], i + 1 == len(cuts)
            if len(clause.split()) > 10 or not stop:
                return None
            if re.search(r"[\u0900-\u097f]", s):
                face = re.search(r"चेहर|आँख|आंख|होंठ|होठ|मुस्क|नज़र|नजर", clause) or re.search(r"(?:रह|हो|दिख|लग|पड़|उठ)\S*\s+(?:\S+\s+)?" + _FINITE + "$", clause)
                if not face or not re.search(_FINITE + r"\s*$", clause) or not re.search(_FINITE + r"\s*$", s[:x]):
                    return None
            elif not _OWN_EN.match(clause) or re.search(r"\b(?:an?|the|and|with|subtle|\w+ly)$", s[:x], re.I) or (not last and len(cuts) > 3):
                return None
            new = s[:x] + s[to:]
            return _tidy(text[:a] + new + text[z:]) if _whole(new) else None
    return None


# "looks at his own hand" where the notes say he holds somebody's wrist (24 Dec,
# picture 21). What he looks at is then said with the notes' own fact.
_HOLDS = re.compile(r"(?:hold|grip|grab|grasp|clutch|catch|twist)\w*\s+(?:(?:onto|on|the|a|an)\s+)*(?:some(?:one|body)|\w+(?:\s\w+)?)['’]s\s+(?:\w+\s+)?(?:wrist|hand|arm|fist)", re.I)
_OWN_NOTE = re.compile(r"\b(?:own|his|her|their) (?:own )?(?:hand|palm|fist)", re.I)
_OWN_HAND = ((re.compile(rf"{W}अपने\s+(?:ही\s+)?हाथ\s+को(?=\s+(?:\S+\s+){{0,2}}?(?:देख|घूर|निहार))"), "पकड़े हुए हाथ को"),
             (re.compile(r"\b(looks?|stares?|gazes?|glances?)( down)? at (?:his|her|their) own hand\b", re.I), r"\1\2 at the hand in the grip"))


def _whose_hand(data: dict[str, Any], parts: list[dict[str, Any]], notes: str) -> list[str]:
    if not _HOLDS.search(notes) or _OWN_NOTE.search(notes):
        return []
    done, narration = [], str(data.get("narration") or "")
    for part in parts:
        text = str(part["text"])
        for rx, put in _OWN_HAND:
            m = rx.search(text)
            if m and narration.count(text.strip()) == 1:
                new = text[:m.start()] + m.expand(put) + text[m.end():]
                narration = narration.replace(text.strip(), new.strip(), 1)
                part["text"] = text = new
                done.append(m.group())
    if done:
        data["narration"] = narration
    return done


def check(data: dict[str, Any], lang: str) -> dict[str, list[str]]:
    """Compare and repair ``data`` in place. Returns what was taken out and what
    stays but is not confirmed (both also kept in ``data["visual_check"]``)."""
    found: dict[str, list[str]] = {"removed": [], "unconfirmed": []}
    if (lang or "")[:2].lower() not in LANGS and (lang or "").lower() not in ("hindi", "hinglish", "english"):
        return found
    notes = notes_of(data)
    seen, said, told, narration = "\n".join(notes), _said(data), _told(data), str(data.get("narration") or "")
    script = [p for p in data.get("script") or [] if isinstance(p, dict)]
    parts = [p for p in script if not p.get("speaker") and str(p.get("kind") or "narration") == "narration" and str(p.get("text") or "").strip()]
    for part in parts:
        text = str(part["text"])
        if narration.count(text.strip()) != 1:
            continue  # heard text and shown text could drift apart
        left: set[tuple[str, str]] = set()
        for _ in range(8):
            todo = [x for x in _unsupported(text, seen, said, told, bool(notes)) if (x[0], text[x[1]:x[2]]) not in left]
            if not todo:
                break
            kind, a, z = todo[0]
            words = " ".join(text[a:z].strip(" ,").split())
            # Without notes only what no picture can show is taken out.
            new = _repair(text, kind, a, z, drop=bool(notes)) if notes or kind in ("guess", "inner") else None
            if new is None:
                left.add((kind, text[a:z]))
                found["unconfirmed"].append(words)
                continue
            narration = narration.replace(text.strip(), new.strip(), 1)
            lead, tail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
            text = f"{lead}{new.strip()}{tail}"
            found["removed"].append(words)
        part["text"] = text
    if found["removed"]:
        data["narration"] = narration
    found["removed"] += _whose_hand(data, parts, seen)
    if notes and not _KIND_RE["smile"][1].search(seen) and not _KIND_RE["smile"][2].search(said):
        for p in script:  # the voice does not smile either
            if p.get("tone") in ("playful", "happy"):
                p["tone"] = "neutral"
    if found["removed"] or found["unconfirmed"]:
        data["visual_check"] = {**found, "notes": bool(notes)}
    return found


def message(found: dict[str, list[str]]) -> str | None:
    if not found["unconfirmed"]:
        return None
    return "Not confirmed by the picture's own notes: " + ", ".join(f"“{x[:60]}”" for x in found["unconfirmed"][:4])

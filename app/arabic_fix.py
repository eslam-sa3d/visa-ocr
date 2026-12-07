"""Checks and corrects the Arabic text read from a data page, offline.

A reader's Arabic mistakes are mostly letters of the same shape with the dots read wrongly (ب ت ث ن ي, ج ح خ, د ذ, ر ز,
س ش, ص ض, ط ظ, ع غ, ف ق) or a letter dropped. Three things here catch them:

- known words: a value of a field whose values come from a short list (place of birth, profession, military status) is
  compared with that list; a reading one or two such slips away from exactly one known value is put right;
- the MRZ: the holder's name is printed in Latin letters in the MRZ, which check digits protect. Each Arabic name word is
  compared with the MRZ word in the same place by its consonants (MOHAMED and محمد both give M H M D); a misread word that
  is close to the usual Arabic spelling of that MRZ word is put right, and a name that does not match the MRZ is flagged;
- a second reader: app/pipeline.py reads the line of a value again with Tesseract's Arabic model, and best_reading() keeps
  the reading that the lists or the MRZ support.

Nothing here accepts a document: every printed field still goes to a person. What was changed is named in
printed.corrected (the field and the way, never a value)."""
from __future__ import annotations

import re
from functools import lru_cache

from .countries import ARABIC_NAMES
from .textutil import normalize_arabic

# Letters a reader confuses with each other: the same body, other dots.
_SAME_SHAPE = ["بتثني", "جحخ", "دذ", "رز", "سش", "صض", "طظ", "عغ", "فق", "هة", "اأإآ", "يى"]
_GROUP = {ch: i for i, g in enumerate(_SAME_SHAPE) for ch in g}

_PLACES = """
القاهرة الجيزة الإسكندرية القليوبية الشرقية الدقهلية الغربية المنوفية البحيرة كفر الشيخ دمياط بورسعيد الإسماعيلية السويس
الفيوم بني سويف المنيا أسيوط سوهاج قنا الأقصر أسوان البحر الأحمر الوادي الجديد مطروح شمال سيناء جنوب سيناء
شبرا الخيمة المحلة الكبرى طنطا الزقازيق المنصورة بنها شبين الكوم دمنهور حلوان العريش الغردقة مرسى مطروح
الرياض جدة مكة المكرمة المدينة المنورة الدمام الخبر الظهران الطائف أبها تبوك بريدة حائل جازان نجران الأحساء ينبع
الكويت الجهراء حولي الفروانية الأحمدي الدوحة الريان الوكرة أبوظبي دبي الشارقة عجمان العين رأس الخيمة الفجيرة
المنامة المحرق مسقط صلالة صحار نزوى عمان الزرقاء إربد العقبة السلط الكرك المفرق مادبا جرش بيروت صيدا صور زحلة
دمشق حلب حمص حماة اللاذقية طرطوس دير الزور بغداد البصرة الموصل أربيل النجف كربلاء السليمانية كركوك
القدس غزة نابلس الخليل رام الله جنين بيت لحم تونس صفاقس سوسة القيروان بنزرت نابل قابس المنستير المهدية أريانة
بن عروس منوبة قفصة مدنين القصرين سيدي بوزيد باجة جندوبة الكاف سليانة زغوان توزر قبلي تطاوين
الجزائر وهران قسنطينة عنابة البليدة سطيف باتنة تلمسان الرباط الدار البيضاء فاس مراكش طنجة مكناس أكادير وجدة تطوان
الخرطوم أم درمان بورتسودان طرابلس بنغازي مصراتة صنعاء عدن تعز الحديدة المكلا مقديشو جيبوتي نواكشوط موروني
"""
# Several words make one place: these are kept together.
_PLACE_PHRASES = ["كفر الشيخ", "بني سويف", "البحر الأحمر", "الوادي الجديد", "شمال سيناء", "جنوب سيناء", "شبرا الخيمة",
                  "المحلة الكبرى", "شبين الكوم", "مرسى مطروح", "مكة المكرمة", "المدينة المنورة", "رأس الخيمة",
                  "دير الزور", "رام الله", "بيت لحم", "بن عروس", "سيدي بوزيد", "الدار البيضاء", "أم درمان"]

_PROFESSIONS = ["طالب", "طالبة", "موظف", "موظفة", "مهندس", "مهندسة", "طبيب", "طبيبة", "طبيب بشري", "طبيب أسنان",
                "طبيب بيطري", "صيدلي", "صيدلانية", "محاسب", "محاسبة", "محاسب قانوني", "محامي", "محامية", "مدرس",
                "مدرسة", "معلم", "معلمة", "ممرض", "ممرضة", "عامل", "عاملة", "سائق", "تاجر", "مدير", "مديرة", "فني",
                "ضابط", "مساعد", "باحث", "باحثة", "ربة منزل", "بدون عمل", "أعمال حرة", "رجل أعمال", "سيدة أعمال",
                "مبرمج", "صحفي", "مزارع", "نجار", "حداد", "كهربائي", "سباك", "طباخ", "خياط", "مصمم", "مستشار",
                "أخصائي", "أستاذ جامعي", "عضو هيئة تدريس", "متقاعد", "بالمعاش", "مقاول", "مشرف", "سكرتير",
                "سكرتيرة", "مندوب مبيعات", "عسكري", "جندي", "مترجم", "طيار", "بحار", "صياد", "مهندس زراعي",
                "مدير عام", "رئيس قسم", "أمين مخزن", "عامل حر", "خبير", "إداري", "إدارية", "كاتب", "مراجع"]

_MILITARY = ["غير مطلوب للتجنيد", "غير مطلوب", "أدى الخدمة العسكرية", "أدى الخدمة", "معاف", "معفى", "إعفاء نهائي",
             "إعفاء مؤقت", "إعفاء", "مؤجل", "تأجيل", "لم يصبه الدور", "تحت الطلب", "احتياط", "تحت الطلب للتجنيد"]

# Usual Arabic spellings of the given names most often seen on Arab passports, with the Latin spellings an MRZ carries.
_NAMES = {
    "محمد": "MOHAMED MOHAMMED MOHAMMAD MUHAMMAD MOHAMAD MOHD MHAMED MUHAMED",
    "أحمد": "AHMED AHMAD AHMET", "محمود": "MAHMOUD MAHMUD MAHMOOD", "مصطفى": "MOSTAFA MUSTAFA MOUSTAFA",
    "علي": "ALI ALY", "حسن": "HASSAN HASAN", "حسين": "HUSSEIN HUSSAIN HOSSAM HUSEIN HOSSEIN", "حسام": "HOSSAM HUSSAM",
    "إبراهيم": "IBRAHIM EBRAHIM IBRAHEEM", "إسماعيل": "ISMAIL ESMAIL", "يوسف": "YOUSSEF YOUSEF YOUSIF YUSUF YOSEF",
    "عمر": "OMAR OMER UMAR", "عثمان": "OSMAN OTHMAN OSMANE", "خالد": "KHALED KHALID", "سعيد": "SAID SAEED SAYED",
    "السيد": "ELSAYED ELSAYYED ALSAYED SAYED", "سيد": "SAYED SAYYED SAID", "عبدالله": "ABDULLAH ABDALLAH ABDELLAH ABDULLA",
    "عبدالرحمن": "ABDELRAHMAN ABDULRAHMAN ABDALRAHMAN ABDERRAHMANE", "عبدالعزيز": "ABDELAZIZ ABDULAZIZ",
    "عبدالرحيم": "ABDELRAHIM ABDULRAHIM", "عبدالحميد": "ABDELHAMID ABDULHAMEED", "عبدالفتاح": "ABDELFATTAH ABDULFATTAH",
    "عبدالمنعم": "ABDELMONEIM ABDELMONEM", "عبدالناصر": "ABDELNASSER", "عبده": "ABDOU ABDO ABDUH",
    "طارق": "TAREK TARIQ TARIK", "تامر": "TAMER THAMER", "ثامر": "THAMER TAMER", "كمال": "KAMAL KAMEL",
    "جمال": "GAMAL JAMAL", "نور": "NOUR NOOR NUR", "سامي": "SAMY SAMI", "سمير": "SAMIR SAMEER", "عادل": "ADEL ADIL",
    "عاطف": "ATEF ATIF", "عصام": "ESSAM ISSAM", "عماد": "EMAD IMAD", "هشام": "HESHAM HISHAM", "وليد": "WALID WALEED",
    "ياسر": "YASSER YASIR YASER", "أسامة": "OSAMA USAMA OUSSAMA", "أيمن": "AYMAN AIMAN", "أشرف": "ASHRAF",
    "شريف": "SHERIF SHARIF", "شادي": "SHADY SHADI", "رامي": "RAMY RAMI", "هاني": "HANY HANI", "مجدي": "MAGDY MAJDI",
    "حمدي": "HAMDY HAMDI", "فتحي": "FATHY FATHI", "صلاح": "SALAH", "فاروق": "FAROUK FARUQ", "منير": "MONIR MOUNIR",
    "ناصر": "NASSER NASER", "نبيل": "NABIL NABEEL", "رضا": "REDA RIDA", "مدحت": "MEDHAT MIDHAT",
    "سعد": "SAAD SAD", "فهد": "FAHAD FAHD", "سلطان": "SULTAN SOLTAN", "سلمان": "SALMAN SULAIMAN", "سليمان": "SOLIMAN SULAIMAN SULEIMAN",
    "فيصل": "FAISAL FAYSAL", "ماجد": "MAJED MAGED MAJID", "منصور": "MANSOUR MANSOOR", "مازن": "MAZEN MAZIN",
    "زياد": "ZIAD ZIYAD", "رشيد": "RACHID RASHID RACHED", "حمزة": "HAMZA HAMZAH", "بلال": "BILAL BELAL",
    "أنس": "ANAS", "معاذ": "MOAZ MUATH MOATH", "عمرو": "AMR AMRO", "كريم": "KARIM KAREEM", "هيثم": "HAITHAM HAYTHAM",
    "وائل": "WAEL WAIL", "مروان": "MARWAN", "نادر": "NADER NADIR", "سامح": "SAMEH", "شوقي": "SHAWKY CHAWKI",
    "فاطمة": "FATMA FATIMA FATEMA FATMAH", "مريم": "MARIAM MARYAM MERIEM", "نورة": "NORA NOURA NOURAH", "سارة": "SARA SARAH",
    "منى": "MONA MUNA", "هدى": "HODA HUDA", "ليلى": "LAILA LEILA LAYLA", "أمل": "AMAL", "إيمان": "EMAN IMAN",
    "آية": "AYA AYAH", "رنا": "RANA", "دينا": "DINA", "ياسمين": "YASMIN YASMINE YASMEEN", "نادية": "NADIA NADIYA",
    "سلمى": "SALMA", "هبة": "HEBA HIBA", "رحاب": "REHAB RIHAB", "شيماء": "SHAIMAA SHAYMAA SHIMAA", "أسماء": "ASMAA ASMA",
    "زينب": "ZEINAB ZAINAB", "خديجة": "KHADIJA KHADIGA", "عائشة": "AISHA AICHA AYSHA", "سعاد": "SOAD SUAD",
    "نجلاء": "NAGLAA NAJLAA", "سهام": "SEHAM SIHAM", "رشا": "RASHA", "داليا": "DALIA", "نهى": "NOHA NUHA",
    "حنان": "HANAN", "منال": "MANAL", "سميرة": "SAMIRA SAMEERA", "وفاء": "WAFAA WAFA", "عبير": "ABEER ABIR",
}


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", normalize_arabic(str(text)).replace("ة", "ه").replace("ى", "ي")).strip(" :.-/")


@lru_cache(maxsize=None)
def _vocab(kind: str) -> tuple[dict, dict]:
    """(phrases, single words): plain form -> as printed."""
    if kind == "place":
        phrases = list(_PLACE_PHRASES) + list(ARABIC_NAMES.values())
        words = [w for w in _PLACES.split() if not any(w in p.split() for p in _PLACE_PHRASES)]
        phrases += words
    elif kind == "profession":
        phrases = list(_PROFESSIONS)
    elif kind == "military":
        phrases = list(_MILITARY)
    else:
        phrases = list(_NAMES)
    by_plain = {_plain(p): p for p in phrases}
    word_list = {}
    for p in phrases:
        for w in p.split():
            word_list.setdefault(_plain(w), w)
    return by_plain, word_list


_FIELD_KIND = {"placeOfBirthArabic": "place", "placeOfIssueArabic": "place", "authorityArabic": "place",
               "professionArabic": "profession", "militaryStatusArabic": "military",
               "motherNameArabic": "name", "fatherNameArabic": "name"}


def distance(a: str, b: str) -> float:
    """Edit distance in which a letter read as another of the same shape (other dots) costs half."""
    a, b = _plain(a), _plain(b)
    prev = [float(j) for j in range(len(b) + 1)]
    for i, ca in enumerate(a, 1):
        cur = [float(i)]
        for j, cb in enumerate(b, 1):
            if ca == cb:
                sub = 0.0
            elif _GROUP.get(ca, -1) == _GROUP.get(cb, -2):
                sub = 0.5
            else:
                sub = 1.0
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + sub))
        prev = cur
    return prev[-1]


def _allowed(n: int) -> float:
    """How far a reading may be from a known value: short words are too alike to correct by much."""
    return 0.5 if n <= 3 else 1.0 if n <= 5 else 1.5 if n <= 8 else 2.0


def _closest(text: str, known: dict) -> tuple[str | None, bool]:
    """(known value as printed, exact). None when no known value is near enough, or two are equally near."""
    p = _plain(text)
    if not p:
        return None, False
    if p in known:
        return known[p], True
    scored = sorted((distance(p, k), k) for k in known if abs(len(k) - len(p)) <= 2)
    if not scored or scored[0][0] > _allowed(len(p)):
        return None, False
    if len(scored) > 1 and scored[1][0] - scored[0][0] < 0.5:
        return None, False                      # two known values fit as well: leave it to the person
    return known[scored[0][1]], False


def fix_value(field: str, text: str) -> tuple[str, str]:
    """(value, how): how is "known" when the value is a known one as read, "dictionary" when it was put right, else ""."""
    kind = _FIELD_KIND.get(field)
    if not kind or not text:
        return text, ""
    phrases, words = _vocab(kind)
    best, exact = _closest(text, phrases)
    if best:
        return (text, "known") if exact else (best, "dictionary")
    # A word inside a longer value is not put right on its own: "قرية بعيدة" is not "قرية بريدة". The value counts as
    # known only when every word of it is.
    parts = str(text).split()
    known = sum(1 for w in parts if _closest(w, words) == (words.get(_plain(w)), True))
    return text, "known" if parts and known == len(parts) else ""


# --- the name against the MRZ -------------------------------------------------------------------------------------------

_AR_SOUND = {"ب": "B", "ت": "T", "ث": "T", "ج": "J", "ح": "H", "خ": "X", "د": "D", "ذ": "Z", "ر": "R", "ز": "Z",
             "س": "S", "ش": "C", "ص": "S", "ض": "D", "ط": "T", "ظ": "Z", "غ": "G", "ف": "F", "ق": "K", "ك": "K",
             "ل": "L", "م": "M", "ن": "N", "ه": "H"}
_LATIN_PAIRS = [("SH", "C"), ("CH", "C"), ("KH", "X"), ("GH", "G"), ("TH", "T"), ("DH", "Z"), ("PH", "F"), ("OU", "")]
_LATIN_SOUND = {"B": "B", "P": "B", "T": "T", "J": "J", "G": "J", "H": "H", "D": "D", "R": "R", "Z": "Z", "S": "S",
                "C": "K", "F": "F", "V": "F", "K": "K", "Q": "K", "L": "L", "M": "M", "N": "N", "X": "KS"}


def _squeeze(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


def arabic_sound(word: str) -> str:
    """The consonants of an Arabic word, in the classes Latin spellings use."""
    w = re.sub(r"ه(?=\s|$)", "", _plain(word))       # a final ة (ه once plain) is a vowel in Latin spellings: FATMA
    return _squeeze("".join(_AR_SOUND.get(ch, "") for ch in w))


def latin_sound(word: str) -> str:
    """The consonants of a Latin spelling, in the same classes: SH, KH, GH, TH, DH, PH are one sound; vowels, W and Y go."""
    w = re.sub(r"[^A-Z]", "", word.upper())
    pairs = dict(_LATIN_PAIRS)
    out, i = [], 0
    while i < len(w):
        if w[i:i + 2] in pairs:
            out.append(pairs[w[i:i + 2]])
            i += 2
        else:
            out.append(_LATIN_SOUND.get(w[i], ""))
            i += 1
    return _squeeze("".join(out))


def _alike(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


@lru_cache(maxsize=None)
def _latin_to_arabic() -> dict:
    """MRZ spelling -> its one usual Arabic spelling. A spelling shared by two names (TAMER: تامر, ثامر) is left out."""
    seen: dict = {}
    for ar, spellings in _NAMES.items():
        for latin in spellings.split():
            seen.setdefault(latin, set()).add(ar)
    return {latin: next(iter(ars)) for latin, ars in seen.items() if len(ars) == 1}


@lru_cache(maxsize=None)
def _known_names() -> set:
    return {_plain(n) for n in _NAMES}


def _align(words: list[str], latin: list[str]) -> list[tuple[float, int, int, str]]:
    """Pairs MRZ words with Arabic words in the order both are printed (an Arabic word may pair with nothing, and two Arabic
    words with one MRZ word: "عبد الله" for ABDALLAH). Only pairs at least half alike count. [(alike, index, words, latin)]"""
    n, m = len(words), len(latin)
    sounds = [latin_sound(w) for w in latin]
    # best[i][j]: the best total pairing words[i:] with latin[j:]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step: dict = {}
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            options = [(best[i + 1][j], ("skip_ar",)), (best[i][j + 1], ("skip_lat",))]
            for k in (1, 2):
                if i + k <= n:
                    s = _alike(arabic_sound("".join(words[i:i + k])), sounds[j])
                    if s >= 0.5:
                        options.append((s + best[i + k][j + 1] - 0.01 * (k - 1), ("pair", k, s)))
            best[i][j], step[i, j] = max(options, key=lambda o: o[0])
    out, i, j = [], 0, 0
    while i < n and j < m:
        move = step[i, j]
        if move[0] == "skip_ar":
            i += 1
        elif move[0] == "skip_lat":
            j += 1
        else:
            out.append((move[2], i, move[1], latin[j]))
            i, j = i + move[1], j + 1
    return out


def check_name(arabic: str, surname: str, given: str) -> dict:
    """Compares the Arabic name with the MRZ name. Returns {"name": the name (words put right where the MRZ and the usual
    spelling agree), "matched": words of the MRZ found, "of": MRZ words, "corrected": bool}."""
    latin = [w for w in re.findall(r"[A-Z]+", f"{given} {surname}".upper()) if len(w) > 1]
    words = str(arabic).split()
    if not latin or not words:
        return {"name": arabic, "matched": 0, "of": len(latin), "corrected": False}
    usual = _latin_to_arabic()
    matched, corrected = 0, False
    for best, best_i, best_n, lw in _align(words, latin):
        spelled = usual.get(lw)
        joined = "".join(words[best_i:best_i + best_n])
        if (spelled and _plain(joined) != _plain(spelled) and _plain(joined) not in _known_names()
                and _plain(" ".join(words[best_i:best_i + best_n])) not in _known_names()
                and distance(joined, spelled) <= _allowed(len(_plain(spelled)))):
            words[best_i:best_i + best_n] = [spelled] + [""] * (best_n - 1)
            corrected, best = True, 1.0
        if best >= 0.67:
            matched += 1
    name = " ".join(w for w in words if w)
    return {"name": name, "matched": matched, "of": len(latin), "corrected": corrected}


def supports(field: str, text: str, document: dict | None = None) -> float:
    """How well a reading is supported: 2 a known value as read, 1 one put right, else 0; for the name, the share of the
    MRZ name it matches (0 to 2)."""
    if not text:
        return -1.0
    if field == "nameArabic":
        d = document or {}
        c = check_name(text, d.get("surname", ""), d.get("givenNames", ""))
        return 2.0 * c["matched"] / max(1, c["of"]) - (0.25 if c["corrected"] else 0.0)
    _, how = fix_value(field, text)
    return {"known": 2.0, "dictionary": 1.0}.get(how, 0.0)


def best_reading(field: str, readings: list[str], document: dict | None = None) -> tuple[str, int]:
    """The reading the lists or the MRZ support best; the first (the main reader's) when none is better. (text, index)."""
    scored = [(supports(field, t, document), -i, t) for i, t in enumerate(readings) if t]
    if not scored:
        return "", -1
    s, neg_i, text = max(scored)
    return text, -neg_i


def apply(fields: dict, document: dict) -> tuple[dict, list[dict]]:
    """Puts the Arabic fields right in place. Returns ({field: how}, flags)."""
    how: dict = {}
    flags: list[dict] = []
    for field in list(fields):
        if field in _FIELD_KIND:
            value, way = fix_value(field, fields[field])
            if way == "dictionary":
                fields[field], how[field] = value, "dictionary"
    name = fields.get("nameArabic")
    if name and (document.get("surname") or document.get("givenNames")):
        c = check_name(name, document.get("surname", ""), document.get("givenNames", ""))
        if c["corrected"]:
            fields["nameArabic"], how["nameArabic"] = c["name"], "mrzName"
        if c["of"] >= 2 and c["matched"] * 2 < c["of"]:
            flags.append({"code": "arabic_name_differs_from_mrz", "severity": "warning",
                          "message": f"Only {c['matched']} of the {c['of']} MRZ name words are found in the Arabic name: "
                                     "it may be misread, or another line was taken. Check it."})
    return how, flags


def _name_words(text: str) -> list[str]:
    """Words of an Arabic name as compared with another spelling of it: "عبد الله" and "عبدالله" are one word."""
    words = _plain(text).split()
    out: list[str] = []
    for w in words:
        if out and out[-1] in ("عبد", "ابو", "أبو"):
            out[-1] += w
        else:
            out.append(w)
    return out


def compare_names(read: str, typed: str) -> str:
    """"same" (the same words, in any order), "close" (the same number of words, each one or two misread letters from the
    typed one) or "different"."""
    a, b = _name_words(read), _name_words(typed)
    if not a or not b:
        return "different"
    if sorted(a) == sorted(b):
        return "same"
    if len(a) != len(b):
        return "different"
    left = list(b)
    for w in a:
        near = min(left, key=lambda t: distance(w, t))
        if distance(w, near) > _allowed(len(near)):
            return "different"
        left.remove(near)
    return "close"

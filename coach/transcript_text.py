"""Turn Devanagari into readable Roman Hindi for transcript display."""

import re
from unicodedata import normalize

HINDI_WORD = re.compile(r"[\u0900-\u0963\u0971-\u097f][\u0900-\u0963\u0971-\u097f\u200c\u200d]*")
SYLLABLE = re.compile(r".़?[ािीुूृॄॅॆेैॉॊोौ्ॢॣ]?[ँंः]?")
DISPLAY_MARKS = str.maketrans("०१२३४५६७८९।॥", "0123456789..")

CONSONANTS = dict(zip(
    "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ",
    "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h l".split(),
))
NUKTA = dict(zip("कखगजडढफय", "q kh gh z r rh f y".split()))
VOWELS = dict(zip("अआइईउऊऋएऐओऔऑ", "a aa i i u oo ri e ai o au o".split()))
VOWEL_MARKS = dict(zip("ािीुूृॄॅॆेैॉॊोौ्ॢॣ",
                       ("aa", "i", "i", "u", "oo", "ri", "ri", "e", "e", "e", "ai", "o", "o", "o", "au", "", "li", "li")))
TAILS = {"ँ": "n", "ं": "n", "ः": "h"}

# Common Hindi spellings and words usually written in English in Hinglish.
COMMON = {
    "अच्छा": "achha", "आज": "aaj", "आप": "aap", "आपका": "aapka",
    "इसका": "iska", "इसमें": "ismein", "ऑप्शन": "option", "का": "ka", "कितना": "kitna",
    "कीमत": "keemat", "क्या": "kya", "गया": "gaya", "चाहिए": "chahiye",
    "ज़्यादा": "zyada", "ज्यादा": "zyada", "ठीक": "theek", "डॉक्टर": "doctor",
    "धन्यवाद": "dhanyavaad", "नहीं": "nahi", "प्लान": "plan", "फ़ायदा": "fayda",
    "फायदा": "fayda", "फ़ॉलो": "follow", "बजट": "budget", "बता": "bata",
    "बताइए": "bataiye", "मैं": "main", "मुझे": "mujhe", "मेरा": "mera", "मेरे": "mere",
    "रहा": "raha", "रही": "rahi", "लिए": "liye", "वाला": "wala", "शुक्रिया": "shukriya", "सस्ता": "sasta",
    "हां": "haan", "हाँ": "haan", "है": "hai", "हैं": "hain", "हूँ": "hoon",
    "हूं": "hoon", "होगा": "hoga",
}


def romanize_word(match):
    word = normalize("NFC", match[0]).replace("\u200c", "").replace("\u200d", "")
    if word in COMMON:
        return COMMON[word]

    syllables = []
    for part in SYLLABLE.findall(word):
        letter, marks = part[0], part[1:]
        tail = TAILS.get(marks[-1:], "")
        if letter in CONSONANTS:
            onset = NUKTA.get(letter, CONSONANTS[letter]) if "़" in marks else CONSONANTS[letter]
            vowel_mark = next((mark for mark in marks if mark in VOWEL_MARKS), None)
            syllables.append((onset, VOWEL_MARKS.get(vowel_mark, "a"), tail, vowel_mark is None))
        elif letter in VOWELS:
            syllables.append(("", VOWELS[letter], tail, False))
        else:
            syllables.append((part, "", "", False))

    # Hindi usually drops an unwritten final 'a', as in महल -> mahal.
    last = len(syllables) - 1
    sounds = []
    for index, (onset, vowel, tail, inherent) in enumerate(syllables):
        if inherent and not tail and index > 0:
            if index == last:
                vowel = ""
            else:
                next_onset, next_vowel, next_tail, next_inherent = syllables[index + 1]
                next_vowel_is_dropped = index + 1 == last and next_inherent and not next_tail
                if syllables[index - 1][1] and next_onset and next_vowel and not next_vowel_is_dropped:
                    vowel = ""
        sounds.append(onset + vowel + tail)
    return "".join(sounds)


def transcript_display_text(text):
    return HINDI_WORD.sub(romanize_word, text).translate(DISPLAY_MARKS)

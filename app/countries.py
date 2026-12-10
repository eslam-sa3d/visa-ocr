"""ISO 3166-1 alpha-3 country names plus ICAO 9303 special codes. Bundled so lookups work offline."""
import re

COUNTRIES = {
 "ABW": "Aruba",
 "AFG": "Afghanistan",
 "AGO": "Angola",
 "AIA": "Anguilla",
 "ALA": "Åland Islands",
 "ALB": "Albania",
 "AND": "Andorra",
 "ARE": "United Arab Emirates",
 "ARG": "Argentina",
 "ARM": "Armenia",
 "ASM": "American Samoa",
 "ATA": "Antarctica",
 "ATF": "French Southern Territories",
 "ATG": "Antigua and Barbuda",
 "AUS": "Australia",
 "AUT": "Austria",
 "AZE": "Azerbaijan",
 "BDI": "Burundi",
 "BEL": "Belgium",
 "BEN": "Benin",
 "BES": "Bonaire, Sint Eustatius and Saba",
 "BFA": "Burkina Faso",
 "BGD": "Bangladesh",
 "BGR": "Bulgaria",
 "BHR": "Bahrain",
 "BHS": "Bahamas",
 "BIH": "Bosnia and Herzegovina",
 "BLM": "Saint Barthélemy",
 "BLR": "Belarus",
 "BLZ": "Belize",
 "BMU": "Bermuda",
 "BOL": "Bolivia",
 "BRA": "Brazil",
 "BRB": "Barbados",
 "BRN": "Brunei Darussalam",
 "BTN": "Bhutan",
 "BVT": "Bouvet Island",
 "BWA": "Botswana",
 "CAF": "Central African Republic",
 "CAN": "Canada",
 "CCK": "Cocos (Keeling) Islands",
 "CHE": "Switzerland",
 "CHL": "Chile",
 "CHN": "China",
 "CIV": "Côte d'Ivoire",
 "CMR": "Cameroon",
 "COD": "Congo, The Democratic Republic of the",
 "COG": "Congo",
 "COK": "Cook Islands",
 "COL": "Colombia",
 "COM": "Comoros",
 "CPV": "Cabo Verde",
 "CRI": "Costa Rica",
 "CUB": "Cuba",
 "CUW": "Curaçao",
 "CXR": "Christmas Island",
 "CYM": "Cayman Islands",
 "CYP": "Cyprus",
 "CZE": "Czechia",
 "D": "Germany",
 "DEU": "Germany",
 "DJI": "Djibouti",
 "DMA": "Dominica",
 "DNK": "Denmark",
 "DOM": "Dominican Republic",
 "DZA": "Algeria",
 "ECU": "Ecuador",
 "EGY": "Egypt",
 "ERI": "Eritrea",
 "ESH": "Western Sahara",
 "ESP": "Spain",
 "EST": "Estonia",
 "ETH": "Ethiopia",
 "EUE": "European Union",
 "FIN": "Finland",
 "FJI": "Fiji",
 "FLK": "Falkland Islands (Malvinas)",
 "FRA": "France",
 "FRO": "Faroe Islands",
 "FSM": "Micronesia, Federated States of",
 "GAB": "Gabon",
 "GBD": "British Overseas Territories citizen",
 "GBN": "British National (Overseas)",
 "GBO": "British Overseas citizen",
 "GBP": "British Protected person",
 "GBR": "United Kingdom",
 "GBS": "British Subject",
 "GEO": "Georgia",
 "GGY": "Guernsey",
 "GHA": "Ghana",
 "GIB": "Gibraltar",
 "GIN": "Guinea",
 "GLP": "Guadeloupe",
 "GMB": "Gambia",
 "GNB": "Guinea-Bissau",
 "GNQ": "Equatorial Guinea",
 "GRC": "Greece",
 "GRD": "Grenada",
 "GRL": "Greenland",
 "GTM": "Guatemala",
 "GUF": "French Guiana",
 "GUM": "Guam",
 "GUY": "Guyana",
 "HKG": "Hong Kong",
 "HMD": "Heard Island and McDonald Islands",
 "HND": "Honduras",
 "HRV": "Croatia",
 "HTI": "Haiti",
 "HUN": "Hungary",
 "IDN": "Indonesia",
 "IMN": "Isle of Man",
 "IND": "India",
 "IOT": "British Indian Ocean Territory",
 "IRL": "Ireland",
 "IRN": "Iran",
 "IRQ": "Iraq",
 "ISL": "Iceland",
 "ISR": "Israel",
 "ITA": "Italy",
 "JAM": "Jamaica",
 "JEY": "Jersey",
 "JOR": "Jordan",
 "JPN": "Japan",
 "KAZ": "Kazakhstan",
 "KEN": "Kenya",
 "KGZ": "Kyrgyzstan",
 "KHM": "Cambodia",
 "KIR": "Kiribati",
 "KNA": "Saint Kitts and Nevis",
 "KOR": "South Korea",
 "KWT": "Kuwait",
 "LAO": "Laos",
 "LBN": "Lebanon",
 "LBR": "Liberia",
 "LBY": "Libya",
 "LCA": "Saint Lucia",
 "LIE": "Liechtenstein",
 "LKA": "Sri Lanka",
 "LSO": "Lesotho",
 "LTU": "Lithuania",
 "LUX": "Luxembourg",
 "LVA": "Latvia",
 "MAC": "Macao",
 "MAF": "Saint Martin (French part)",
 "MAR": "Morocco",
 "MCO": "Monaco",
 "MDA": "Moldova",
 "MDG": "Madagascar",
 "MDV": "Maldives",
 "MEX": "Mexico",
 "MHL": "Marshall Islands",
 "MKD": "North Macedonia",
 "MLI": "Mali",
 "MLT": "Malta",
 "MMR": "Myanmar",
 "MNE": "Montenegro",
 "MNG": "Mongolia",
 "MNP": "Northern Mariana Islands",
 "MOZ": "Mozambique",
 "MRT": "Mauritania",
 "MSR": "Montserrat",
 "MTQ": "Martinique",
 "MUS": "Mauritius",
 "MWI": "Malawi",
 "MYS": "Malaysia",
 "MYT": "Mayotte",
 "NAM": "Namibia",
 "NCL": "New Caledonia",
 "NER": "Niger",
 "NFK": "Norfolk Island",
 "NGA": "Nigeria",
 "NIC": "Nicaragua",
 "NIU": "Niue",
 "NLD": "Netherlands",
 "NOR": "Norway",
 "NPL": "Nepal",
 "NRU": "Nauru",
 "NZL": "New Zealand",
 "OMN": "Oman",
 "PAK": "Pakistan",
 "PAN": "Panama",
 "PCN": "Pitcairn",
 "PER": "Peru",
 "PHL": "Philippines",
 "PLW": "Palau",
 "PNG": "Papua New Guinea",
 "POL": "Poland",
 "PRI": "Puerto Rico",
 "PRK": "North Korea",
 "PRT": "Portugal",
 "PRY": "Paraguay",
 "PSE": "Palestine, State of",
 "PYF": "French Polynesia",
 "QAT": "Qatar",
 "REU": "Réunion",
 "RKS": "Kosovo",
 "ROU": "Romania",
 "RUS": "Russian Federation",
 "RWA": "Rwanda",
 "SAU": "Saudi Arabia",
 "SDN": "Sudan",
 "SEN": "Senegal",
 "SGP": "Singapore",
 "SGS": "South Georgia and the South Sandwich Islands",
 "SHN": "Saint Helena, Ascension and Tristan da Cunha",
 "SJM": "Svalbard and Jan Mayen",
 "SLB": "Solomon Islands",
 "SLE": "Sierra Leone",
 "SLV": "El Salvador",
 "SMR": "San Marino",
 "SOM": "Somalia",
 "SPM": "Saint Pierre and Miquelon",
 "SRB": "Serbia",
 "SSD": "South Sudan",
 "STP": "Sao Tome and Principe",
 "SUR": "Suriname",
 "SVK": "Slovakia",
 "SVN": "Slovenia",
 "SWE": "Sweden",
 "SWZ": "Eswatini",
 "SXM": "Sint Maarten (Dutch part)",
 "SYC": "Seychelles",
 "SYR": "Syria",
 "TCA": "Turks and Caicos Islands",
 "TCD": "Chad",
 "TGO": "Togo",
 "THA": "Thailand",
 "TJK": "Tajikistan",
 "TKL": "Tokelau",
 "TKM": "Turkmenistan",
 "TLS": "Timor-Leste",
 "TON": "Tonga",
 "TTO": "Trinidad and Tobago",
 "TUN": "Tunisia",
 "TUR": "Türkiye",
 "TUV": "Tuvalu",
 "TWN": "Taiwan",
 "TZA": "Tanzania",
 "UGA": "Uganda",
 "UKR": "Ukraine",
 "UMI": "United States Minor Outlying Islands",
 "UNA": "United Nations agency",
 "UNK": "Kosovo",
 "UNO": "United Nations",
 "URY": "Uruguay",
 "USA": "United States",
 "UTO": "Utopia (ICAO specimen)",
 "UZB": "Uzbekistan",
 "VAT": "Holy See (Vatican City State)",
 "VCT": "Saint Vincent and the Grenadines",
 "VEN": "Venezuela",
 "VGB": "Virgin Islands, British",
 "VIR": "Virgin Islands, U.S.",
 "VNM": "Vietnam",
 "VUT": "Vanuatu",
 "WLF": "Wallis and Futuna",
 "WSM": "Samoa",
 "EUE": "European Union",
 "GBD": "British Overseas Territories citizen",
 "GBN": "British National (Overseas)",
 "GBO": "British Overseas citizen",
 "GBP": "British Protected person",
 "GBS": "British Subject",
 "RKS": "Kosovo",
 "UNA": "United Nations agency",
 "UNO": "United Nations",
 "XKX": "Kosovo",
 "XXA": "Stateless person",
 "XXB": "Refugee",
 "XXC": "Refugee (other)",
 "XXX": "Unspecified / stateless",
 # Organisations that issue travel documents (Doc 9303 Part 3, codes for other issuers)
 "XBA": "African Development Bank",
 "XIM": "African Export-Import Bank",
 "XCC": "Caribbean Community",
 "XCE": "Council of Europe",
 "XCO": "Common Market for Eastern and Southern Africa",
 "XDC": "Southern African Development Community",
 "XEC": "Economic Community of West African States",
 "XES": "Organisation of Eastern Caribbean States",
 "XMP": "Parliamentary Assembly of the Mediterranean",
 "XOM": "Sovereign Military Order of Malta",
 "XPO": "International Criminal Police Organization (INTERPOL)",
 "YEM": "Yemen",
 "ZAF": "South Africa",
 "ZMB": "Zambia",
 "ZWE": "Zimbabwe"
}


def country_name(code: str) -> str:
    return COUNTRIES.get((code or "").strip("<").upper(), "")


# Codes in the table that ICAO Doc 9303 uses but ISO 3166-1 does not: Germany's "D", the British nationality classes, Kosovo,
# the United Nations, the EU, stateless persons and refugees, the specimen country and the organisations that issue documents.
ICAO_ONLY = frozenset("D EUE GBD GBN GBO GBP GBS RKS UNA UNK UNO UTO XBA XCC XCE XCO XDC XEC XES XIM XKX XMP XOM XPO "
                      "XXA XXB XXC XXX".split())
# The ICAO codes that stand for an ISO country: Germany, and the British nationality classes (all of the United Kingdom).
_ICAO_TO_ISO = {"D": "DEU", "GBD": "GBR", "GBN": "GBR", "GBO": "GBR", "GBP": "GBR", "GBS": "GBR"}


def iso_alpha3(code: str) -> str:
    """The ISO 3166-1 alpha-3 code for a code as a document prints it (D -> DEU, GBD -> GBR, SAU -> SAU); empty when there
    is no ISO country for it (UNO, XXA, RKS, EUE) or the code is unknown."""
    c = (code or "").strip("<").upper()
    if c in _ICAO_TO_ISO:
        return _ICAO_TO_ISO[c]
    return c if c in COUNTRIES and c not in ICAO_ONLY else ""


# Arabic names as printed on GCC IDs -> ISO alpha-3 (common resident nationalities; extend as needed)
ARABIC_COUNTRIES = {
    "مصر": "EGY", "السعوديه": "SAU", "السعودية": "SAU", "الهند": "IND", "باكستان": "PAK", "بنجلاديش": "BGD",
    "بنغلاديش": "BGD", "الفلبين": "PHL", "السودان": "SDN", "اليمن": "YEM", "سوريا": "SYR", "الاردن": "JOR",
    "لبنان": "LBN", "فلسطين": "PSE", "العراق": "IRQ", "الكويت": "KWT", "الامارات": "ARE", "البحرين": "BHR",
    "عمان": "OMN", "قطر": "QAT", "المغرب": "MAR", "تونس": "TUN", "الجزائر": "DZA", "ليبيا": "LBY",
    "اثيوبيا": "ETH", "اريتريا": "ERI", "نيبال": "NPL", "سريلانكا": "LKA", "اندونيسيا": "IDN", "تركيا": "TUR",
    "ايران": "IRN", "افغانستان": "AFG", "كينيا": "KEN", "نيجيريا": "NGA", "اوغندا": "UGA", "الصومال": "SOM",
    "موريتانيا": "MRT", "جيبوتي": "DJI", "الصين": "CHN", "بريطانيا": "GBR", "امريكا": "USA",
    "الولايات المتحده": "USA", "الولايات المتحدة": "USA", "تشاد": "TCD", "الكاميرون": "CMR", "غانا": "GHA",
}


# Nationalities as GCC cards print them: an adjective, not the country's name (BAHRAINI, هندي). English as printed in capitals;
# Arabic in its masculine form (the feminine adds ة/ه and is matched too). ISO alpha-3.
DEMONYMS = {
    "BAHRAINI": "BHR", "SAUDI": "SAU", "EMIRATI": "ARE", "KUWAITI": "KWT", "OMANI": "OMN", "QATARI": "QAT",
    "YEMENI": "YEM", "EGYPTIAN": "EGY", "JORDANIAN": "JOR", "SYRIAN": "SYR", "LEBANESE": "LBN", "PALESTINIAN": "PSE",
    "IRAQI": "IRQ", "SUDANESE": "SDN", "MOROCCAN": "MAR", "TUNISIAN": "TUN", "ALGERIAN": "DZA", "LIBYAN": "LBY",
    "MAURITANIAN": "MRT", "SOMALI": "SOM", "DJIBOUTIAN": "DJI", "COMORIAN": "COM", "INDIAN": "IND", "PAKISTANI": "PAK",
    "BANGLADESHI": "BGD", "FILIPINO": "PHL", "FILIPINA": "PHL", "PHILIPPINE": "PHL", "NEPALI": "NPL", "NEPALESE": "NPL",
    "SRI LANKAN": "LKA", "INDONESIAN": "IDN", "ETHIOPIAN": "ETH", "ERITREAN": "ERI", "KENYAN": "KEN", "UGANDAN": "UGA",
    "NIGERIAN": "NGA", "GHANAIAN": "GHA", "CAMEROONIAN": "CMR", "CHADIAN": "TCD", "TURKISH": "TUR", "IRANIAN": "IRN",
    "AFGHAN": "AFG", "CHINESE": "CHN", "BRITISH": "GBR", "AMERICAN": "USA", "FRENCH": "FRA", "GERMAN": "DEU",
    "CANADIAN": "CAN", "AUSTRALIAN": "AUS", "THAI": "THA", "VIETNAMESE": "VNM", "MYANMAR": "MMR", "BURMESE": "MMR",
    "SOUTH AFRICAN": "ZAF", "TANZANIAN": "TZA", "RWANDAN": "RWA", "MALAYSIAN": "MYS", "RUSSIAN": "RUS",
}
ARABIC_DEMONYMS = {
    "بحريني": "BHR", "سعودي": "SAU", "اماراتي": "ARE", "كويتي": "KWT", "عماني": "OMN", "قطري": "QAT", "يمني": "YEM",
    "مصري": "EGY", "اردني": "JOR", "سوري": "SYR", "لبناني": "LBN", "فلسطيني": "PSE", "عراقي": "IRQ", "سوداني": "SDN",
    "مغربي": "MAR", "تونسي": "TUN", "جزائري": "DZA", "ليبي": "LBY", "موريتاني": "MRT", "صومالي": "SOM", "جيبوتي": "DJI",
    "هندي": "IND", "باكستاني": "PAK", "بنجلاديشي": "BGD", "بنغلاديشي": "BGD", "بنقلاديشي": "BGD", "فلبيني": "PHL",
    "نيبالي": "NPL", "سريلانكي": "LKA", "اندونيسي": "IDN", "اثيوبي": "ETH", "اريتري": "ERI", "كيني": "KEN",
    "اوغندي": "UGA", "نيجيري": "NGA", "غاني": "GHA", "كاميروني": "CMR", "تشادي": "TCD", "تركي": "TUR", "ايراني": "IRN",
    "افغاني": "AFG", "صيني": "CHN", "بريطاني": "GBR", "امريكي": "USA", "فرنسي": "FRA", "الماني": "DEU",
}


def demonym_code(text: str) -> str:
    """ISO code for a nationality printed as an adjective ("BAHRAINI", "هندي", "هندية"), as a whole word; "" otherwise."""
    from .textutil import normalize_arabic
    t = (text or "").strip()
    up = " " + re.sub(r"[^A-Z ]+", " ", t.upper()) + " "
    for word in sorted(DEMONYMS, key=len, reverse=True):
        if f" {word} " in up:
            return DEMONYMS[word]
    n = normalize_arabic(t).replace("ة", "ه").replace("ى", "ي")
    for word in sorted(ARABIC_DEMONYMS, key=len, reverse=True):
        w = normalize_arabic(word)
        if re.search(r"(?<![\u0600-\u06ff])(?:ال)?" + re.escape(w) + r"(?:ه)?(?![\u0600-\u06ff])", n):
            return ARABIC_DEMONYMS[word]
    return ""


def arabic_country_code(text: str) -> str:
    from .textutil import normalize_arabic
    t = normalize_arabic(text or "").strip()
    return ARABIC_COUNTRIES.get(t) or ARABIC_COUNTRIES.get(text.strip(), "")


# The 22 member states of the League of Arab States (ISO alpha-3). Their passports print the holder's details in Arabic too.
ARAB_STATES = frozenset({"DZA", "BHR", "COM", "DJI", "EGY", "IRQ", "JOR", "KWT", "LBN", "LBY", "MRT", "MAR", "OMN", "PSE",
                         "QAT", "SAU", "SOM", "SDN", "SYR", "TUN", "ARE", "YEM"})

# Country names in Arabic, by ISO alpha-3 code: every Arab state and the nationalities most often seen in the Gulf.
ARABIC_NAMES = {
    "DZA": "الجزائر", "BHR": "البحرين", "COM": "جزر القمر", "DJI": "جيبوتي", "EGY": "مصر", "IRQ": "العراق",
    "JOR": "الأردن", "KWT": "الكويت", "LBN": "لبنان", "LBY": "ليبيا", "MRT": "موريتانيا", "MAR": "المغرب",
    "OMN": "عُمان", "PSE": "فلسطين", "QAT": "قطر", "SAU": "المملكة العربية السعودية", "SOM": "الصومال",
    "SDN": "السودان", "SYR": "سوريا", "TUN": "تونس", "ARE": "الإمارات العربية المتحدة", "YEM": "اليمن",
    "IND": "الهند", "PAK": "باكستان", "BGD": "بنغلاديش", "PHL": "الفلبين", "IDN": "إندونيسيا", "NPL": "نيبال",
    "LKA": "سريلانكا", "ETH": "إثيوبيا", "ERI": "إريتريا", "KEN": "كينيا", "UGA": "أوغندا", "NGA": "نيجيريا",
    "TUR": "تركيا", "IRN": "إيران", "AFG": "أفغانستان", "CHN": "الصين", "GBR": "المملكة المتحدة",
    "USA": "الولايات المتحدة", "TCD": "تشاد", "CMR": "الكاميرون", "GHA": "غانا", "FRA": "فرنسا", "DEU": "ألمانيا",
}


def _mrz_code(code: str) -> str:
    return (code or "").strip("<").upper()


def arabic_country_name(code: str) -> str:
    """The country's name in Arabic from its MRZ code (for example JOR -> الأردن); empty for an unknown code."""
    from .countries_ar import NAMES_AR
    return NAMES_AR.get(_mrz_code(code), ("", ""))[0]


def arabic_nationality(code: str) -> str:
    """The nationality word in Arabic from its MRZ code (JOR -> أردني), or the country's name where no such word exists
    (UNO -> الأمم المتحدة); empty for an unknown code."""
    from .countries_ar import NAMES_AR
    name, word = NAMES_AR.get(_mrz_code(code), ("", ""))
    return word or name


def is_arab_state(code: str) -> bool:
    return (code or "").strip("<").upper() in ARAB_STATES

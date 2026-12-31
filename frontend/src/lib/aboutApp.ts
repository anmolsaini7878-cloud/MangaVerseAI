// What the welcome window says. Only what this version really does; the
// limits are sorted by where they come from, so Google is not blamed for the app.

export const ABOUT_EVENT = "mangaverse:show-about";
const SEEN_KEY = "mangaverse.about.seen";

type Store = Pick<Storage, "getItem" | "setItem">;
const local = (): Store | null => { try { return window.localStorage; } catch { return null; } };

/** Was the welcome closed on this browser before? */
export function aboutSeen(store: Store | null = local()): boolean {
  try { return store?.getItem(SEEN_KEY) === "1"; } catch { return false; }
}
export function rememberAboutSeen(store: Store | null = local()): void {
  try { store?.setItem(SEEN_KEY, "1"); } catch { /* storage switched off: shown again next time */ }
}

/** By itself only once, and never over a book or a voice. */
export const welcomeMayOpen = (o: { seen: boolean; reading: boolean; voice: string }) =>
  !o.seen && !o.reading && o.voice !== "playing" && o.voice !== "loading" && o.voice !== "paused";

export const INTRO = "MangaVerseAI is your personal AI-powered manga, manhwa, manhua, comic and book reading companion. It helps you understand and enjoy reading materials through AI-powered image understanding, OCR, multilingual narration and synchronized reading experiences.";

export const FEATURES = [
  { icon: "library", title: "Comics and books", text: "Manga, manhwa, manhua and comics (PDF, CBZ, ZIP, images), novels and books (EPUB, PDF, Word, ODT, RTF, TXT, HTML, Markdown, FB2, MOBI and AZW3 without copy protection)." },
  { icon: "ocr", title: "Reads the pictures", text: "OCR on this computer, plus image understanding by Gemini if you switch it on." },
  { icon: "headphones", title: "Narration", text: "Hindi and English first; also Japanese, Mandarin, Spanish and Korean where a voice is available." },
  { icon: "reader", title: "Four ways to read", text: "Manga Reader, Magic Copy, Story Mode and Books." },
  { icon: "pages", title: "Your pace", text: "Automatic or manual reading, several page layouts, zoom, and your place is kept." },
  { icon: "lock", title: "Yours", text: "Your library stays on this computer. You add your own Gemini key, and pages are sent only with your consent." },
] as const;

export interface LimitGroup { id: "google" | "app" | "device"; title: string; lead: string; items: { title: string; text: string }[] }

export const LIMITS: LimitGroup[] = [
  { id: "google", title: "Google Gemini", lead: "Outside MangaVerseAI's direct control",
    items: [
      { title: "Slow answers", text: "Preparing narration can take longer when Gemini is busy or in high demand." },
      { title: "Temporary errors", text: "Gemini can time out or be unavailable for a while. MangaVerseAI cannot control Google's servers." },
      { title: "Free-tier limits", text: "Google may set usage limits. When one is reached, some AI features stop until Google allows requests again." },
      { title: "Changes by Google", text: "Models, quotas and the API can change or be withdrawn." },
    ] },
  { id: "app", title: "MangaVerseAI itself", lead: "Our side, not Google's",
    items: [
      { title: "Reading mistakes", text: "AI can misread a picture, confuse speakers or mistake what happens. Some results need your correction. About OCR, see the note below." },
      { title: "Not everything works perfectly", text: "Some files, page layouts and languages work better than others, and the app can have faults of its own." },
      { title: "AI needs a key and the internet", text: "Image understanding and new AI narration need a working connection and your Gemini key. Saved narration and local content may still open without them, depending on the feature." },
    ] },
  { id: "device", title: "Your device and its voices", lead: "Differs from one computer or phone to another",
    items: [
      { title: "Voices", text: "Which voices exist, how they pronounce words and how natural they sound depends on the language and the voices available here." },
      { title: "Speed and connection", text: "A slower computer or connection makes OCR, voices and AI take longer." },
    ] },
];

/** The owner's own words about OCR, in both languages; the app has no other text in Hindi yet. */
export const OCR_NOTE = {
  en: { title: "A Note About OCR Accuracy", text: [
    "MangaVerseAI is continuously improved to provide a better reading and narration experience. However, OCR is not perfect and cannot guarantee 100% accuracy on every page, image, language or text style.",
    "Some text, speech bubbles, sound effects, names or reading orders may occasionally be missed or interpreted incorrectly.",
    "If you encounter a problem, please let us know. We genuinely want to improve MangaVerseAI, and we will do our best to investigate and fix reproducible issues.",
    "Thank you for using MangaVerseAI and helping us make it better.",
  ] },
  hi: { title: "OCR की सटीकता के बारे में एक ज़रूरी जानकारी", text: [
    "MangaVerseAI को बेहतर रीडिंग और नैरेशन अनुभव देने के लिए लगातार सुधारा जा रहा है। हालांकि, OCR तकनीक पूरी तरह सटीक नहीं होती और हर पेज, इमेज, भाषा या टेक्स्ट स्टाइल में 100% सही परिणाम की गारंटी नहीं दी जा सकती।",
    "कभी-कभी कुछ टेक्स्ट, डायलॉग बबल, साउंड इफेक्ट, नाम या पढ़ने का क्रम गलत पहचाना जा सकता है या छूट सकता है।",
    "अगर आपको कोई समस्या मिलती है, तो हमें ज़रूर बताएं। हम MangaVerseAI को बेहतर बनाने के लिए गंभीरता से प्रयास करेंगे और दोबारा उत्पन्न की जा सकने वाली समस्याओं को ठीक करने की पूरी कोशिश करेंगे।",
    "MangaVerseAI इस्तेमाल करने और इसे बेहतर बनाने में मदद करने के लिए धन्यवाद।",
  ] },
} as const;

export const RECOMMENDED = { id: "gemini-3.6-flash", name: "Gemini 3.6 Flash" } as const;
export const ALTERNATIVE = { id: "gemini-3.8-flash", name: "Gemini 3.8 Flash" } as const;
export const WHY_RECOMMENDED = "Gemini 3.6 Flash is currently our recommended default model for MangaVerseAI because our comparative image-reading tests showed better text extraction, dialogue ordering, speaker identification and narration completeness than Gemini 3.1 Flash-Lite.";
export const TEST_BASIS = "How far this goes: one test page and one request per model (26 December 2026), narrated in English. Other pages and languages may differ.";
export const ALTERNATIVE_NOTE = "Can be chosen in Settings. We have not compared it with 3.6 Flash, so we do not say which is better. It can be temporarily unavailable at Google.";

/** Google's problem with a model that is active now, in a few words; "" = none known. */
export function troubleNow(p: { state?: string; reason?: string } | undefined): string {
  if (!p?.state || p.state === "ok") return "";
  if (p.state === "exhausted") return "Usage limit reached for now";
  if (p.state === "blocked") return p.reason === "invalid_key" ? "Your key was refused by Google" : "Not available for your key";
  return p.reason === "network" ? "Cannot be reached right now" : "Temporarily unavailable right now";
}

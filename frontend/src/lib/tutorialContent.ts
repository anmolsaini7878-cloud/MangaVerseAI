// Listenable tutorial content. English + Hindi (natural Hinglish, matching the
// owner's narration preference). Every topic describes features that exist
// in this app, using the real button names.
export type TutorialLang = "en" | "hi";

export interface TutorialTopic {
  id: string;
  icon: string;
  /** Route where the user can try it, if any. */
  tryAt?: string;
  title: Record<TutorialLang, string>;
  body: Record<TutorialLang, string>;
}

export const TUTORIAL_TOPICS: TutorialTopic[] = [
  {
    id: "welcome", icon: "👋",
    title: { en: "Welcome to MangaVerse", hi: "MangaVerse में आपका स्वागत है" },
    body: {
      en: "MangaVerse reads your manga, comics and novels aloud like a storyteller. Everything stays on your computer. AI is optional, and it only ever tells what is really on the page — it never invents story, characters or dialogue.",
      hi: "MangaVerse आपकी manga, comics और novels को एक storyteller की तरह पढ़कर सुनाता है। सब कुछ आपके computer पर ही रहता है। AI optional है, और वो सिर्फ वही बताता है जो page पर सच में है — अपनी तरफ से कोई story, character या dialogue नहीं बनाता।",
    },
  },
  {
    id: "import", icon: "📥", tryAt: "/library",
    title: { en: "Add a book", hi: "Book add करना" },
    body: {
      en: "Open the Library and import a PDF or a folder of page images. Books and novels — EPUB, Word, PDF, Kindle files without copy protection, text and more — open in the Books page with their own layout. Your files are copied into the app's own data folder, so the original files are never changed.",
      hi: "Library खोलिए और कोई PDF या pages की images वाला folder import कीजिए। Books और novels — EPUB, Word, PDF, बिना copy protection वाली Kindle files, text वगैरह — Books page में अपने असली layout के साथ खुलती हैं। Files app के अपने data folder में copy होती हैं, तो आपकी original files कभी change नहीं होतीं।",
    },
  },
  {
    id: "reader", icon: "📖", tryAt: "/reader",
    title: { en: "Reading pages", hi: "Pages पढ़ना" },
    body: {
      en: "In the Reader, use the arrow keys, the Next and Previous buttons, or swipe on a phone. Your exact page is saved automatically, so you continue right where you stopped — even on another device.",
      hi: "Reader में arrow keys, Next और Previous buttons, या phone पर swipe से pages बदलिए। आपका exact page अपने आप save होता है, तो आप वहीं से शुरू करते हैं जहाँ रुके थे — दूसरे device पर भी।",
    },
  },
  {
    id: "direction", icon: "↔️", tryAt: "/reader",
    title: { en: "Manga direction and page modes", hi: "Manga direction और page modes" },
    body: {
      en: "Manga is usually read right to left. Use the reading-direction button to switch, and the arrow keys follow it. You can also choose single page, double page spread, or vertical scrolling.",
      hi: "Manga आमतौर पर right से left पढ़ी जाती है। Reading-direction button से switch कीजिए, arrow keys भी उसी हिसाब से चलेंगी। आप single page, double page spread या vertical scrolling भी चुन सकते हैं।",
    },
  },
  {
    id: "select-area", icon: "⬚", tryAt: "/reader",
    title: { en: "Narrate just one area", hi: "सिर्फ एक हिस्सा सुनना" },
    body: {
      en: "Press Select area, then drag a box over a speech bubble or panel. Narrate area reads only the text inside that box. You can also bookmark or highlight that exact area.",
      hi: "Select area दबाइए और किसी speech bubble या panel पर box drag कीजिए। Narrate area सिर्फ उसी box के अंदर का text पढ़ता है। आप उसी हिस्से को bookmark या highlight भी कर सकते हैं।",
    },
  },
  {
    id: "notes", icon: "🔖", tryAt: "/reader",
    title: { en: "Bookmarks, notes and highlights", hi: "Bookmarks, notes और highlights" },
    body: {
      en: "Press B or the bookmark button to bookmark a page. The tools panel lists your bookmarks, notes and highlights, and one tap jumps back to them. The thumbnail strip shows bookmarked pages too.",
      hi: "Page bookmark करने के लिए B या bookmark button दबाइए। Tools panel में आपके सारे bookmarks, notes और highlights दिखते हैं, और एक tap से आप वहाँ वापस पहुँच जाते हैं। Thumbnail strip में भी bookmarked pages दिखते हैं।",
    },
  },
  {
    id: "story-mode", icon: "🎧", tryAt: "/story",
    title: { en: "Story Mode", hi: "Story Mode" },
    body: {
      en: "Story Mode narrates the book page by page. In Auto mode it turns the page only after the narration really finishes, and it never silently skips a page. Pause, resume and stop work at any time.",
      hi: "Story Mode book को page by page सुनाता है। Auto mode में page तभी बदलता है जब narration सच में खत्म हो जाए, और कोई page चुपचाप skip नहीं होता। Pause, resume और stop कभी भी काम करते हैं।",
    },
  },
  {
    id: "ai", icon: "✨", tryAt: "/settings",
    title: { en: "Optional AI storyteller", hi: "Optional AI storyteller" },
    body: {
      en: "If you add your own free Gemini key in Settings, AI narrate story turns each page into natural storytelling. Pages are sent to Gemini only after you give consent. Without a key, MangaVerse reads the page text found by OCR, and says so honestly.",
      hi: "अगर आप Settings में अपनी free Gemini key add करते हैं, तो AI narrate story हर page को natural storytelling में बदल देता है। Pages Gemini को तभी भेजे जाते हैं जब आप consent देते हैं। Key के बिना MangaVerse OCR से मिला page text पढ़ता है, और ये साफ-साफ बताता है।",
    },
  },
  {
    id: "style", icon: "🎭", tryAt: "/story",
    title: { en: "Storytelling style and language", hi: "Storytelling style और language" },
    body: {
      en: "Choose a style such as calm, suspenseful, horror, romance, action or comedy. The style changes how the story is told, never what happens. Narration languages are Hindi, English, Japanese, Mandarin, Spanish and Korean. Hindi mode speaks natural Hinglish.",
      hi: "Calm, suspenseful, horror, romance, action या comedy जैसा style चुनिए। Style सिर्फ ये बदलता है कि story कैसे सुनाई जाए, ये नहीं कि story में क्या होता है। Narration languages हैं: Hindi, English, Japanese, Mandarin, Spanish और Korean। Hindi mode में natural Hinglish बोली जाती है।",
    },
  },
  {
    id: "voices", icon: "🗣️", tryAt: "/settings",
    title: { en: "Voices: offline and online", hi: "Voices: offline और online" },
    body: {
      en: "Browser voices are always free. Some are offline; others are online voices that need internet, and the browser sends the text to its speech service. Mithi is an optional local Hindi and English voice that works fully offline. Speed, pitch and volume are in the voice controls.",
      hi: "Browser voices हमेशा free होती हैं। कुछ offline चलती हैं, और कुछ online voices हैं जिन्हें internet चाहिए — उनमें browser text को अपनी speech service पर भेजता है। Mithi एक optional local Hindi और English voice है जो पूरी तरह offline चलती है। Speed, pitch और volume voice controls में मिलते हैं।",
    },
  },
  {
    id: "dialogue", icon: "💬", tryAt: "/story",
    title: { en: "Dialogue that feels alive", hi: "Dialogue जो ज़िंदा लगे" },
    body: {
      en: "With AI narration and a browser voice, each page is performed: the narrator and every speaking character get a slightly different voice, with short natural pauses and pacing that follows the mood the page shows.",
      hi: "AI narration और browser voice के साथ हर page perform होता है: narrator और हर बोलने वाले character की आवाज़ थोड़ी अलग होती है, बीच में छोटे natural pauses होते हैं, और pace page के mood के हिसाब से चलती है।",
    },
  },
  {
    id: "pronunciation", icon: "🔤", tryAt: "/story",
    title: { en: "Teach pronunciation", hi: "Pronunciation सिखाना" },
    body: {
      en: "In Story tools, open Say it and add a word with how it should sound, for one book or all books. Every voice then uses it. Only the spoken audio changes; the page text stays exactly as written.",
      hi: "Story tools में Say it खोलिए और कोई word add कीजिए कि उसे कैसे बोलना है — एक book के लिए या सारी books के लिए। फिर हर voice उसी तरह बोलेगी। सिर्फ बोली जाने वाली audio बदलती है, page का text वैसा ही रहता है।",
    },
  },
  {
    id: "queue", icon: "📋", tryAt: "/story",
    title: { en: "Narration queue and sleep timer", hi: "Narration queue और sleep timer" },
    body: {
      en: "In Story tools, the Queue tab lets you line up pages, page ranges or your own text, reorder them, repeat them and save the queue. The sleep timer (😴) is in Story Mode, the Reader's full screen bar, Books and Magic Copy-Paste. It stops narration after some minutes or after the current page (in Books, the current section), and your place is kept so you can resume.",
      hi: "Story tools के Queue tab में आप pages, page ranges या अपना text line up कर सकते हैं, उन्हें reorder या repeat कर सकते हैं और queue save कर सकते हैं। Sleep timer (😴) Story Mode, Reader की full screen bar, Books और Magic Copy-Paste में है। यह कुछ minutes बाद या current page के बाद (Books में current section के बाद) narration रोक देता है, और आपकी जगह save रहती है ताकि आप resume कर सकें।",
    },
  },
  {
    id: "recap", icon: "🧠", tryAt: "/story",
    title: { en: "Recap, summaries and story memory", hi: "Recap, summaries और story memory" },
    body: {
      en: "Story tools can recap where you left off, summarise the story so far, and keep a memory of characters and events. They only use pages you have already reached, so there are no spoilers. You can edit or reset the memory.",
      hi: "Story tools आपको recap दे सकते हैं कि आप कहाँ रुके थे, अब तक की story का summary बना सकते हैं, और characters और events की memory रख सकते हैं। ये सिर्फ वही pages use करते हैं जहाँ तक आप पहुँच चुके हैं, तो कोई spoiler नहीं। Memory को आप edit या reset कर सकते हैं।",
    },
  },
  {
    id: "phone", icon: "📱", tryAt: "/settings",
    title: { en: "Phone and other devices", hi: "Phone और दूसरे devices" },
    body: {
      en: "MangaVerse works on phones and tablets. To use it on your home Wi-Fi, turn on Devices in Settings and pair your phone with the PIN shown on the computer. It is meant for your home network only; MangaVerse does not open anything to the internet.",
      hi: "MangaVerse phones और tablets पर भी चलता है। घर के Wi-Fi पर use करने के लिए Settings में Devices on कीजिए और computer पर दिखे PIN से phone pair कीजिए। ये सिर्फ आपके home network के लिए है; MangaVerse internet पर कुछ भी open नहीं करता।",
    },
  },
  {
    id: "backup", icon: "💾", tryAt: "/settings",
    title: { en: "Backup and privacy", hi: "Backup और privacy" },
    body: {
      en: "Use Backup in Settings to download your bookmarks, notes, progress and settings, and restore them later with a preview first. API keys are never included in backups and are never shown in the app.",
      hi: "Settings में Backup से अपने bookmarks, notes, progress और settings download कीजिए, और बाद में पहले preview देखकर restore कीजिए। API keys कभी backup में नहीं जातीं और app में कभी दिखाई नहीं जातीं।",
    },
  },
];

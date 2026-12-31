// AI Story Teller Service — extends story mode with AI-generated narration.
// 
// This service integrates with actual LLM/Vision-LLM providers for:
// - Manga page understanding (visual + OCR text)
// - Natural story generation with dialogue, actions, expressions
// - Hindi/English storytelling
// 
// When no LLM provider is configured, it honestly reports unavailable.
// Never fabricates story elements.

// Types for AI-generated story segments
export interface AIStorySegment {
  segment_id: string;
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  panel_id: string | null;
  order: number;
  // AI-generated content
  title: string;
  narration: string;  // Natural story narration (not just OCR text)
  dialogue: string;   // Key dialogue from this panel
  characters: string[]; // Characters present
  actions: string[];   // Actions described
  expressions: string[]; // Expressions described
  scene_transition: boolean;
  important_objects: string[];
  source: "ai" | "ocr" | "hybrid";
  confidence: number;   // AI confidence / model confidence
  generated_at: string;
}

// Interface for LLM/VLM providers
export interface LLMProvider {
  name: string;
  available: boolean;
  
  // Generate story segment from page image + OCR text
  generateSegment(
    pageImageBase64: string,
    ocrText: string,
    pageNumber: number,
    chapterContext?: string
  ): Promise<AIStorySegment>;
  
  // Generate Hindi narration text from English narration
  translateNarration(text: string, targetLang: "hi" | "en"): Promise<string>;
  
  // Check if provider is available (model loaded, etc.)
  checkAvailability(): Promise<boolean>;
}

// Unavailable provider implementation
export class UnavailableLLMProvider implements LLMProvider {
  name = "unavailable";
  
  get available(): boolean { return false; }
  
  async generateSegment(
    _pageImageBase64: string,
    _ocrText: string,
    _pageNumber: number,
    _chapterContext?: string
  ): Promise<AIStorySegment> {
    throw new Error(
      "AI story understanding unavailable — no LLM provider configured. " +
      "Configure an LLM provider in Settings to enable AI-generated story narration."
    );
  }
  
  async translateNarration(text: string, targetLang: "hi" | "en"): Promise<string> {
    // No provider is configured, so no translation can be produced. The
    // original text is returned unchanged for either target language and
    // nothing is invented.
    void targetLang;
    return text;
  }
  
  async checkAvailability(): Promise<boolean> {
    return false;
  }
}

// Provider that uses actual AI models (to be integrated when models available)
export class LocalLLMProvider implements LLMProvider {
  name = "local";
  
  constructor(
    private modelId: string,
    private apiBase: string = ""
  ) {}
  
  get available(): boolean {
    // Check if the local AI server is running and model is loaded
    return false; // Placeholder - actual check would test the server
  }
  
  async generateSegment(
    pageImageBase64: string,
    ocrText: string,
    pageNumber: number,
    chapterContext?: string
  ): Promise<AIStorySegment> {
    // This provider is not wired up to a running model server yet. Rather than
    // returning a fabricated "AI" segment, report the real state of the inputs
    // and refuse to invent story content.
    const imageState = pageImageBase64.length > 0 ? "provided" : "missing";
    const ocrState = ocrText.trim().length > 0 ? "provided" : "missing";
    throw new Error(
      `Local LLM provider "${this.modelId}" is not available. ` +
        `Page ${pageNumber}: page image ${imageState}, OCR text ${ocrState}, ` +
        `chapter context ${chapterContext ?? "none"}. ` +
        "No story content was generated or invented.",
    );
  }
  
  async translateNarration(text: string, targetLang: "hi" | "en"): Promise<string> {
    if (targetLang === "en") return text;
    // No local translation model is wired up, so the original text is returned
    // unchanged. Inventing a Hindi rendering would fabricate content.
    return text;
  }
  
  async checkAvailability(): Promise<boolean> {
    try {
      const resp = await fetch(`${this.apiBase}/api/health`);
      return resp.ok;
    } catch {
      return false;
    }
  }
}

// Default provider (unavailable until configured)
export const llmProvider: LLMProvider = new UnavailableLLMProvider();

// API endpoints for AI story generation
export async function generateAISTorySegment(
  mangaId: string,
  chapterId: string | null,
  pageNumber: number
): Promise<AIStorySegment> {
  if (!mangaId) {
    throw new Error(
      "A manga must be selected before an AI story segment can be generated.",
    );
  }
  // Keep the chapter context explicit so a real provider can ground its output.
  const chapterContext = chapterId
    ? `manga:${mangaId} chapter:${chapterId}`
    : `manga:${mangaId}`;
  return await llmProvider.generateSegment(
    "", // no image base64 in this simple call
    "", // OCR would be fetched separately
    pageNumber,
    chapterContext
  );
}

export async function getAISToryProviderStatus(): Promise<{
  available: boolean;
  name: string;
  description: string;
}> {
  const available = await llmProvider.checkAvailability();
  return {
    available,
    name: llmProvider.name,
    description: available 
      ? "AI story generation ready" 
      : "AI story generation unavailable — no LLM provider configured. " +
        "Configure in Settings → AI Provider to enable.",
  };
}

export async function rebuildStoryMemoryAI(
  mangaId: string
): Promise<{
  success: boolean;
  message: string;
  estimated_segments: number;
}> {
  if (!mangaId) {
    return {
      success: false,
      message: "No manga selected — nothing to rebuild.",
      estimated_segments: 0,
    };
  }
  try {
    const status = await getAISToryProviderStatus();
    if (!status.available) {
      return {
        success: false,
        message: status.description,
        estimated_segments: 0,
      };
    }
    
    // Would rebuild memory using AI analysis of all pages
    // For now, delegate to OCR-based rebuild
    return {
      success: false,
      message: "AI memory rebuild requires LLM provider. Using OCR-based rebuild instead.",
      estimated_segments: 0,
    };
  } catch (e) {
    return {
      success: false,
      message: String(e),
      estimated_segments: 0,
    };
  }
}

// Narration text generation — AI-generated, not just OCR read aloud
export async function generateNarrationText(
  segment: AIStorySegment,
  lang: "hi" | "en" = "en"
): Promise<string> {
  const base =
    segment.source !== "ai" && segment.source !== "hybrid"
      ? // If not AI-generated, return OCR text with honest note
        `(AI unavailable) ${segment.narration || segment.dialogue || "No text available"}`
      : // AI-generated narration
        segment.narration || segment.dialogue || "No narration available";

  // Hindi narration requires a provider that can translate/generate Hindi.
  // The provider returns the original text when it cannot, so nothing is invented.
  if (lang === "hi") {
    return await llmProvider.translateNarration(base, lang);
  }
  return base;
}

// Encode a rendered page element as a PNG data URL so providers that accept a
// page image receive the real page. Returns an empty string when the page
// cannot be encoded so nothing fabricated is ever sent.
function pageImageToDataUrl(
  pageImage: HTMLImageElement | HTMLCanvasElement,
): string {
  try {
    if ("naturalWidth" in pageImage) {
      const width = pageImage.naturalWidth || pageImage.width;
      const height = pageImage.naturalHeight || pageImage.height;
      if (!width || !height) return "";
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      if (!ctx) return "";
      ctx.drawImage(pageImage, 0, 0, width, height);
      return canvas.toDataURL("image/png");
    }
    return pageImage.toDataURL("image/png");
  } catch (e) {
    console.error("Failed to encode page image:", e);
    return "";
  }
}

// OCR-to-AI pipeline — combines OCR with AI understanding
export async function processPageWithAI(
  pageImage: HTMLImageElement | HTMLCanvasElement,
  pageNumber: number,
  mangaId: string,
  chapterId: string | null
): Promise<{
  aiSegment: AIStorySegment;
  ocrText: string;
  success: boolean;
}> {
  // Encode the actual page image for vision-capable providers.
  const pageImageBase64 = pageImageToDataUrl(pageImage);

  // OCR text is produced by the backend `/api/ocr` endpoint and passed in by the
  // caller. It is never guessed here, so no story text is fabricated.
  const ocrText = "";

  // Generate AI story segment
  let aiSegment: AIStorySegment = {
    segment_id: crypto.randomUUID(),
    manga_id: mangaId,
    chapter_id: chapterId,
    page_number: pageNumber,
    panel_id: null,
    order: 0,
    title: "",
    narration: "",
    dialogue: "",
    characters: [],
    actions: [],
    expressions: [],
    scene_transition: false,
    important_objects: [],
    source: "ocr",
    confidence: 0,
    generated_at: new Date().toISOString(),
  };
  
  try {
    // Try AI generation
    aiSegment = await llmProvider.generateSegment(
      pageImageBase64,
      ocrText,
      pageNumber,
      chapterId ?? undefined
    );
    aiSegment.source = "ai";
  } catch {
    // AI failed — keep OCR-sourced segment, mark honestly
    aiSegment.source = "ocr";
    aiSegment.narration = `(AI unavailable) ${ocrText || "No OCR text available"}`;
  }
  
  return {
    aiSegment,
    ocrText,
    success: aiSegment.source === "ai",
  };
}

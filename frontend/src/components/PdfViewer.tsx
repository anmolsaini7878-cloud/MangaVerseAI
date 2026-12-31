import { useCallback, useEffect, useRef, useState } from "react";
import type { PdfDocument } from "../pdfjs";
import { renderPageToCanvas } from "../pdfjs";

interface PdfViewerProps {
  doc: PdfDocument;
  pageNum: number;
  numPages: number;
  onPageChange: (page: number) => void;
}

export function PdfViewer({ doc, pageNum, numPages, onPageChange }: PdfViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const thumbsRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1.2);
  const [rendering, setRendering] = useState(false);
  const [renderError, setRenderError] = useState<string | null>(null);
  const renderSeq = useRef(0);

  // Render main page.
  useEffect(() => {
    let cancelled = false;
    const seq = ++renderSeq.current;
    setRendering(true);
    setRenderError(null);
    (async () => {
      try {
        const canvas = canvasRef.current;
        if (!canvas) return;
        await renderPageToCanvas(doc, pageNum, canvas, scale);
        if (cancelled || seq !== renderSeq.current) return;
      } catch (e) {
        if (!cancelled) setRenderError(e instanceof Error ? e.message : String(e));
      } finally {
        if (!cancelled && seq === renderSeq.current) setRendering(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [doc, pageNum, scale]);

  // Render thumbnails once per doc.
  useEffect(() => {
    let cancelled = false;
    const container = thumbsRef.current;
    if (!container) return;
    container.innerHTML = "";
    (async () => {
      for (let p = 1; p <= numPages; p++) {
        if (cancelled) return;
        const wrap = document.createElement("button");
        wrap.className = "thumb";
        wrap.dataset.page = String(p);
        wrap.title = `Page ${p}`;
        wrap.onclick = () => onPageChange(p);
        const canvas = document.createElement("canvas");
        const label = document.createElement("span");
        label.textContent = String(p);
        wrap.appendChild(canvas);
        wrap.appendChild(label);
        container.appendChild(wrap);
        try {
          await renderPageToCanvas(doc, p, canvas, 0.18);
        } catch {
          /* thumbnail best-effort */
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [doc, numPages, onPageChange]);

  // Highlight current thumbnail.
  useEffect(() => {
    const container = thumbsRef.current;
    if (!container) return;
    container.querySelectorAll(".thumb").forEach((el) => {
      el.classList.toggle("active", (el as HTMLElement).dataset.page === String(pageNum));
    });
  }, [pageNum, numPages]);

  const go = useCallback(
    (p: number) => {
      const clamped = Math.max(1, Math.min(numPages, p));
      onPageChange(clamped);
    },
    [numPages, onPageChange],
  );

  return (
    <div className="pdf-viewer">
      <div className="viewer-toolbar">
        <div className="page-nav">
          <button onClick={() => go(1)} disabled={pageNum <= 1} title="First page" aria-label="First page">⏮</button>
          <button onClick={() => go(pageNum - 1)} disabled={pageNum <= 1} title="Previous page" aria-label="Previous page">◀ Prev</button>
          <span className="page-indicator">
            Page{" "}
            <input
              type="number"
              min={1}
              max={numPages}
              value={pageNum}
              onChange={(e) => go(Number(e.target.value) || 1)}
              aria-label="Page number"
            />{" "}
            / {numPages}
          </span>
          <button onClick={() => go(pageNum + 1)} disabled={pageNum >= numPages} title="Next page" aria-label="Next page">Next ▶</button>
          <button onClick={() => go(numPages)} disabled={pageNum >= numPages} title="Last page" aria-label="Last page">⏭</button>
        </div>
        <div className="zoom">
          <button onClick={() => setScale((s) => Math.max(0.4, s - 0.2))} aria-label="Zoom out">−</button>
          <span>{Math.round(scale * 100)}%</span>
          <button onClick={() => setScale((s) => Math.min(4, s + 0.2))} aria-label="Zoom in">+</button>
        </div>
        {rendering && <span className="muted">Rendering…</span>}
      </div>
      {renderError && <p className="error">Page render error: {renderError}</p>}
      <div className="viewer-body">
        <div className="thumbnails" ref={thumbsRef} aria-label="Page thumbnails" />
        <div className="page-stage">
          <canvas ref={canvasRef} aria-label={`PDF page ${pageNum}`} />
        </div>
      </div>
    </div>
  );
}

import { useRef } from "react";

interface PdfImportProps {
  onFile: (file: File) => void;
  busy: boolean;
  fileName: string | null;
  backendOnline: boolean | null;
}

export function PdfImport({ onFile, busy, fileName, backendOnline }: PdfImportProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <section className="import" aria-label="PDF import">
      <input
        ref={inputRef}
        type="file"
        accept="application/pdf,.pdf"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = ""; // allow re-import of same file
        }}
        disabled={busy}
      />
      <button className="primary" onClick={() => inputRef.current?.click()} disabled={busy}>
        {busy ? "Importing…" : "Import PDF"}
      </button>
      {fileName && <span className="muted">Loaded: {fileName}</span>}
      {backendOnline === false && (
        <span className="warn">Backend offline — PDF rendering + PDF.js text still work; OCR &amp; backend extraction unavailable.</span>
      )}
    </section>
  );
}

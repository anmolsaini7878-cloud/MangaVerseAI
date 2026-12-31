// A control is switched off while its choice is being saved, and the browser
// then takes the focus from it: the next key press went nowhere. Call this when
// saving starts and the answer when it is over.
export function keepFocus(doc: Document = document, later: (f: () => void) => void = (f) => { setTimeout(f, 50); }): () => void {
  const at = doc.activeElement as HTMLElement | null;
  if (!at || at === doc.body) return () => undefined;
  return () => later(() => {
    // Only if nothing else was chosen meanwhile.
    if (at.isConnected && (!doc.activeElement || doc.activeElement === doc.body)) at.focus({ preventScroll: true });
  });
}

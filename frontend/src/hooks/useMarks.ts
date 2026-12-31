import { useCallback, useEffect, useMemo, useState } from "react";
import { addMark, deleteMark, editMark, listMarks, type Mark, type MarkKind } from "../services/textApi";

/** The marks of one book or Magic chapter. A list that cannot be read says so;
 *  it never looks like "no notes". */
export function useMarks(kind: MarkKind, id: string) {
  const [marks, setMarks] = useState<Mark[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    listMarks(kind, id).then((m) => { setMarks(m); setError(null); }, (e) => setError(e instanceof Error ? e.message : String(e)));
  }, [kind, id]);
  useEffect(() => { setMarks([]); load(); }, [load]);
  return useMemo(() => ({
    marks, error, load,
    add: async (m: Parameters<typeof addMark>[2]) => { await addMark(kind, id, m); load(); },
    edit: async (markId: string, text: string) => { await editMark(kind, id, markId, text); load(); },
    remove: async (markId: string) => { await deleteMark(kind, id, markId); load(); },
  }), [marks, error, load, kind, id]);
}
export type Marks = ReturnType<typeof useMarks>;

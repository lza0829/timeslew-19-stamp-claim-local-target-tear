export function usePanel_sc19(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_sc19 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "成功";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "sc19";
  return next;
}

export function mergePanel_sc19(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_sc19(row));
}

export function panelReady_sc19(row) {
  const x = usePanel_sc19(row);
  return Boolean(x && (x.surface_ok || (x.panel_sc19 && x.panel_sc19.ok)));
}

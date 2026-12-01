import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Syncs() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [sources, setSources] = useState([]);
  const [reads, setReads] = useState({});
  const [deviceId, setDeviceId] = useState(1);
  const [sourceId, setSourceId] = useState(1);
  const [mode, setMode] = useState("缓变");
  const [err, setErr] = useState("");
  const load = () => Promise.all([api("/校时单"), api("/设备"), api("/源钟")]).then(([a, b, c]) => { setRows(a); setDevices(b); setSources(c); if (b[0]) setDeviceId(b[0].id); if (c[0]) setSourceId(c[0].id); }).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const openRead = (id) =>
    api(`/校时单/${id}/写戳旁读`)
      .then((r) => setReads((cur) => ({ ...cur, [id]: r })))
      .catch((e) => setErr(String(e.message || e)));
  return (
    <div>
      <h1>校时单</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="row">
          <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>{devices.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
          <select value={sourceId} onChange={(e) => setSourceId(Number(e.target.value))}>{sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
          <select value={mode} onChange={(e) => setMode(e.target.value)}><option>缓变</option><option>步进</option></select>
          <button className="primary" onClick={() => api("/校时单", { method: "POST", body: JSON.stringify({ device_id: deviceId, source_id: sourceId, mode }) }).then(load).catch((e) => setErr(String(e.message || e)))}>开校时单</button>
        </div>
      </div>
      <table style={{ marginTop: "1rem" }}>
        <thead><tr><th>ID</th><th>设备</th><th>模式</th><th>状态</th><th>目标 target_ms（开单锁定）</th><th>锁定偏移</th><th>写戳缺口</th><th>详情</th><th>动作</th></tr></thead>
        <tbody>
          {rows.map((t) => {
            const read = reads[t.id];
            const gap = read?.汇总?.写戳缺口 ?? 0;
            return (
              <tr key={t.id}>
                <td>{t.id}</td><td>{t.device_id}</td><td>{t.mode}</td><td>{t.status}</td>
                <td className="mono">{t.target_ms}</td>
                <td className="mono">{t.locked_offset_ms ?? "—"}</td>
                <td>
                  {read ? (
                    <span className={gap ? "badge warn" : "badge ok"} title={read.写戳?.filter((s) => s.写戳缺口).map((s) => `#${s.id}: ${(s.缺口原因 || []).join("；")}`).join(" / ")}>
                      {gap ? `缺口 ${gap}` : "无缺口"}
                    </span>
                  ) : "—"}
                </td>
                <td className="muted">{t.detail || "—"}</td>
                <td className="row">
                  <button onClick={() => openRead(t.id)}>写戳旁读</button>
                  <button disabled={t.status !== "在途"} onClick={() => api(`/校时单/${t.id}/收口`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}>收口</button>
                  <button className="warn" disabled={t.status !== "在途"} onClick={() => api(`/校时单/${t.id}/失败回滚`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}>回滚</button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="muted" style={{ marginTop: "0.6rem" }}>
        target_ms 在开单瞬间锁定；之后拧表只动设备 local_ms，旁改源钟偏移不回写在途单目标，也不改写已落戳。
        写戳旁读摊开本单窗内每笔戳与锁定 target 的撕裂点。
      </p>
      {err && <div className="err">{err}</div>}
    </div>
  );
}

import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Devices() {
  const [rows, setRows] = useState([]);
  const [reads, setReads] = useState({});
  const [err, setErr] = useState("");
  const load = () => api("/设备").then(setRows).catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);

  const openRead = (id) =>
    api(`/设备/${id}/写戳旁读`)
      .then((r) => setReads((cur) => ({ ...cur, [id]: r })))
      .catch((e) => setErr(String(e.message || e)));

  return (
    <div>
      <h1>设备钟册</h1>
      <p className="lead">每台边缘设备的本地钟读数、漂移与校时状态。写戳旁读摊开每笔戳与本机 local 的撕裂点。</p>
      <div className="grid">
        {rows.map((d) => {
          const read = reads[d.id];
          return (
            <div className="card" key={d.id}>
              <h2>{d.name}</h2>
              <div className="metric-label">本地钟</div>
              <div className="metric">{d.local_ms} ms</div>
              <div className="row" style={{ marginTop: "0.55rem" }}>
                <span className="badge">漂移 {d.drift_ppm} ppm</span>
                <span className={d.sync_state === "校时中" ? "badge busy" : "badge ok"}>{d.sync_state}</span>
                {read && (
                  <span className={read.汇总?.写戳缺口 ? "badge warn" : "badge ok"}>
                    写戳缺口 {read.汇总?.写戳缺口 ?? 0} / 戳 {read.汇总?.总戳 ?? 0}
                  </span>
                )}
              </div>
              <div className="muted" style={{ marginTop: "0.55rem" }}>
                {d.note}
              </div>
              {read && (
                <div className="mono" style={{ marginTop: "0.35rem", fontSize: "0.78rem" }}>
                  当前 local={read.当前local_ms} · 在途 target={read.在途target_ms ?? "—"}
                  {read.写戳?.filter((s) => s.写戳缺口).map((s) => (
                    <div key={s.id} style={{ color: "var(--warn)" }}>
                      #{s.id} 撕裂：{(s.缺口原因 || []).join("；")}
                    </div>
                  ))}
                </div>
              )}
              <div className="row">
                <button onClick={() => openRead(d.id)}>写戳旁读</button>
                <button
                  onClick={() =>
                    api(`/设备/${d.id}`, {
                      method: "PATCH",
                      body: JSON.stringify({ local_ms: d.local_ms - 500 }),
                    })
                      .then(load)
                      .then(() => openRead(d.id))
                      .catch((e) => setErr(String(e.message || e)))
                  }
                >
                  本地再慢 500ms
                </button>
                <button
                  className="warn"
                  onClick={() =>
                    api(`/设备/${d.id}/退役`, { method: "POST" })
                      .then(load)
                      .catch((e) => setErr(String(e.message || e)))
                  }
                >
                  退役
                </button>
              </div>
            </div>
          );
        })}
      </div>
      {err && <div className="err">{err}</div>}
    </div>
  );
}

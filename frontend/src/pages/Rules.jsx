import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Rules() {
  const [rules, setRules] = useState(null);
  const [read, setRead] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/钟规").then(setRules).catch((e) => setErr(String(e.message || e)));
  const loadRead = () => api("/钟规/写戳旁读").then(setRead).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); loadRead(); }, []);
  if (!rules) return <div><h1>钟规</h1>{err && <div className="err">{err}</div>}</div>;
  return (
    <div>
      <h1>钟规</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="mono">默认模式 {rules.default_mode}</div>
        <div className="mono">步进阈值 {rules.step_threshold_ms} ms</div>
        <div className="mono">拧速 {rules.slew_rate_ppm} ppm</div>
        <div className="mono" style={{ marginTop: "0.5rem" }}>
          写戳跟随（口径分叉）：
          <span className={rules.stamp_follow === "跟新钟" ? "badge busy" : "badge warn"}>{rules.stamp_follow}</span>
        </div>
        <ul className="muted" style={{ marginTop: "0.4rem", lineHeight: 1.7 }}>
          <li><b>跟新钟</b>：在途窗内 stamp_ms = 校时单锁定 target_ms（听在途目标新钟）。</li>
          <li><b>跟旧钟</b>：在途窗内 stamp_ms = 设备册当前 local_ms（听尚未拧到位的本地旧钟）。</li>
          <li>空闲无单时无论开关在哪，都只听 local_ms，不吃在途跟随口径。</li>
          <li>开关与写戳共用一把写锁：切换不会插进一笔戳中间，每笔戳只有一个真源。</li>
        </ul>
        <div className="row">
          <button onClick={() => api("/钟规", { method: "PATCH", body: JSON.stringify({ stamp_follow: rules.stamp_follow === "跟新钟" ? "跟旧钟" : "跟新钟" }) }).then(load).then(loadRead).catch((e) => setErr(String(e.message || e)))}>切换写戳跟随（{rules.stamp_follow === "跟新钟" ? "改为跟旧钟" : "改为跟新钟"}）</button>
          <button onClick={() => api("/钟规", { method: "PATCH", body: JSON.stringify({ default_mode: rules.default_mode === "缓变" ? "步进" : "缓变" }) }).then(load).catch((e) => setErr(String(e.message || e)))}>切换默认模式</button>
        </div>
      </div>

      <div className="card" style={{ marginTop: "0.8rem" }}>
        <h2>钟规跟随旁读</h2>
        {read ? (
          <>
            <div className="mono" style={{ fontSize: "0.82rem" }}>
              下一笔口径：{read.下一笔口径?.口径 || "—"}
              {read.下一笔口径?.stamp_ms != null && (
                <> → stamp_ms = <b>{read.下一笔口径.stamp_ms}</b>（local {read.下一笔口径.local_ms} / target {read.下一笔口径.target_ms ?? "—"}）</>
              )}
            </div>
            <div className="row" style={{ marginTop: "0.5rem" }}>
              <span className={read.写戳缺口未结 ? "badge warn" : "badge ok"}>
                写戳缺口 {read.写戳缺口未结 ? `未结（${read.汇总?.写戳缺口} 笔）` : "无"}
              </span>
              <span className={read.读侧已对齐 ? "badge ok" : "badge warn"}>
                {read.读侧已对齐 ? "读侧已对齐" : "读侧未对齐（缺口未结不得自称已对齐）"}
              </span>
            </div>
            <div className="muted" style={{ marginTop: "0.4rem", fontSize: "0.78rem" }}>
              已写成 {read.汇总?.已写成 ?? 0} / 总戳 {read.汇总?.总戳 ?? 0}；已对齐 {read.汇总?.已对齐 ?? 0}
            </div>
          </>
        ) : (
          <div className="empty">暂无旁读</div>
        )}
      </div>
      {err && <div className="err">{err}</div>}
    </div>
  );
}

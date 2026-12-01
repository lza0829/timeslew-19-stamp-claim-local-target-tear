import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api";

const BASIS_LABEL = {
  target_ms: "听在途 target（新钟）",
  local_ms: "听设备 local（旧钟）",
  idle_local_ms: "空闲无单·只听 local",
  legacy: "遗留行（无快照）",
};

function basisBadge(basis) {
  if (basis === "target_ms") return "badge busy";
  if (basis === "local_ms") return "badge warn";
  if (basis === "idle_local_ms") return "badge ok";
  return "badge";
}

function replayCell(ok) {
  if (ok === true) return <span className="badge ok">相符</span>;
  if (ok === false) return <span className="badge warn">错账</span>;
  return <span className="badge">无快照不可核</span>;
}

const panel_mark_sc19 = true
const panelRead_sc19 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Stamps() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [rules, setRules] = useState(null);
  const [deviceId, setDeviceId] = useState(1);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = () =>
    Promise.all([api("/写戳/重放"), api("/设备"), api("/校时单"), api("/钟规")])
      .then(([s, d, t, r]) => {
        setRows(s);
        setDevices(d);
        setTickets(t);
        setRules(r);
        if (d[0]) setDeviceId((cur) => cur || d[0].id);
      })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => {
    load();
  }, []);

  const device = devices.find((d) => d.id === deviceId);
  const openTicket = useMemo(
    () => tickets.find((t) => t.device_id === deviceId && t.status === "在途"),
    [tickets, deviceId]
  );

  // 落戳前口径预览：下一笔 stamp_ms 会等于谁——后端同口径判定，前端只如实呈现。
  const preview = useMemo(() => {
    if (!device || !rules) return null;
    const local = device.local_ms;
    if (!openTicket) {
      return { basis: "idle_local_ms", stamp_ms: local, target: null, note: "空闲无单：只听本地钟，不吃在途跟随口径" };
    }
    const target = openTicket.target_ms;
    if (rules.stamp_follow === "跟新钟") {
      return { basis: "target_ms", stamp_ms: target, target, local, note: "跟新钟：戳时刻 = 在途单 target_ms" };
    }
    return { basis: "local_ms", stamp_ms: local, target, local, note: "跟旧钟：戳时刻 = 设备册当前 local_ms" };
  }, [device, rules, openTicket]);

  const write = (fail = false) => {
    setBusy(true);
    api("/写戳", { method: "POST", body: JSON.stringify({ device_id: deviceId, payload: "现场事件", fail_after_decide: fail }) })
      .then(load)
      .catch((e) => {
        setErr(String(e.message || e));
        load(); // 半截失败后也要回读，核对无残留
      })
      .finally(() => setBusy(false));
  };

  return (
    <div>
      <h1>在途写戳</h1>
      <p className="muted">
        同一在途窗内一笔 stamp_ms 只有一个真源：跟旧钟听设备册 local_ms，跟新钟听在途单 target_ms，由后端在同一写事务内判定并快照。
      </p>

      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="row">
          <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>
            {devices.map((d) => (
              <option key={d.id} value={d.id}>{d.name}</option>
            ))}
          </select>
          <button className="primary" disabled={busy} onClick={() => write(false)}>写下一条戳</button>
          <button className="warn" disabled={busy} onClick={() => write(true)}>演练半截失败（应回滚）</button>
          <button onClick={load}>刷新</button>
        </div>

        {preview && (
          <div className="grid" style={{ marginTop: "0.8rem" }}>
            <div className="card">
              <div className="metric-label">设备册当前 local_ms</div>
              <div className="metric mono">{device?.local_ms}</div>
            </div>
            <div className="card">
              <div className="metric-label">在途单 target_ms（锁定）</div>
              <div className="metric mono">{preview.target ?? "—（无在途单）"}</div>
            </div>
            <div className="card">
              <div className="metric-label">钟规跟随 / 下一笔戳将落</div>
              <div className="metric mono">
                {rules?.stamp_follow} → <span className={basisBadge(preview.basis)}>{BASIS_LABEL[preview.basis]}</span>
              </div>
              <div className="muted" style={{ marginTop: "0.3rem" }}>{preview.note}</div>
              <div className="mono" style={{ marginTop: "0.3rem" }}>下一笔 stamp_ms = {preview.stamp_ms}</div>
            </div>
          </div>
        )}
      </div>

      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th><th>设备</th><th>戳 stamp_ms</th><th>真源口径</th><th>跟随</th>
            <th>当时 local 快照</th><th>当时 target 快照</th><th>重放期望</th><th>库内核对</th><th>在途单</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.id}</td>
              <td>{r.device_id}</td>
              <td className="mono">{r.stamp_ms}</td>
              <td><span className={basisBadge(r.basis)}>{BASIS_LABEL[r.basis] || r.basis}</span></td>
              <td>{r.follow}</td>
              <td className="mono">{r.local_snapshot_ms ?? "—"}</td>
              <td className="mono">{r.target_snapshot_ms ?? "—"}</td>
              <td className="mono">{r.expected_ms ?? "—"}</td>
              <td>{replayCell(r.ok)}</td>
              <td>{r.ticket_id || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {err && <div className="err">{err}（已回读，确认无半截残留后可继续）</div>}
    </div>
  );
}

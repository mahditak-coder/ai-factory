/*
 * Phase 10 — ONE canonical decision surface for the mobile Workspace.
 *
 * Reads only canonical request state (/api/requests) and acts only through the
 * existing one-shot approval APIs. No parallel workflow, no parallel approval,
 * no browser-local state, no fabricated PASS. All untrusted text is inserted
 * with textContent. `?legacy=1` restores the previous decision surfaces.
 */
(function () {
  "use strict";
  const unified = new URLSearchParams(location.search).get("legacy") !== "1";
  const card = document.getElementById("riCard");
  const actions = document.getElementById("dcActions");
  const next = document.getElementById("riNext");
  if (!card || !actions) return;
  if (unified) {
    const legacy = document.getElementById("interactCard");
    if (legacy) legacy.hidden = true;
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function clear() { actions.replaceChildren(); }
  function say(text) {
    if (next) { next.hidden = false; next.textContent = String(text); }
  }
  async function post(path, body) {
    const r = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      credentials: "same-origin", body: JSON.stringify(body || {})
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || ("HTTP " + r.status));
    return d;
  }
  function button(label, handler, cls) {
    const b = el("button", cls || "wsdc-btn", label);
    b.type = "button";
    b.onclick = async function () {
      b.disabled = true;
      try { await handler(); await refresh(); }
      catch (e) { say("خطا: " + (e && e.message ? e.message : "نامشخص")); }
      finally { b.disabled = false; }
    };
    return b;
  }

  function render(rec, project) {
    clear();
    if (!rec) { say("هنوز درخواستی ثبت نشده است."); return; }
    const status = String(rec.status || "");
    const missing = ((rec.clarification || {}).missing || [])
      .filter(function (m) { return m && m.essential; });
    if (status === "NEEDS_CLARIFICATION" && missing.length) {
      const q = missing[0];
      say("قدم بعدی: پاسخ به سؤال ضروری «" + (q.id || "؟") + "» — " +
          (q.why || "برای ادامه لازم است"));
      const input = el("input");
      input.type = "text";
      input.placeholder = "پاسخ شما";
      input.setAttribute("aria-label", "پاسخ به سؤال ضروری");
      actions.appendChild(input);
      actions.appendChild(button("ثبت پاسخ", function () {
        return post("/api/requests/answer", {
          request_id: rec.request_id, question_id: q.id, answer: input.value
        });
      }, "wsdc-btn approve"));
    } else if (status === "AWAITING_APPROVAL") {
      say("قدم بعدی: تأیید صریح برنامه — تا تأیید، اجرایی صورت نخواهد گرفت.");
      actions.appendChild(button("تأیید صریح برنامه", async function () {
        const p = await post("/api/requests/approval-token", {
          request_id: rec.request_id
        });
        const token = p.approval && (p.approval.confirm_token ||
          p.approval.token);
        if (!token) throw new Error("confirmation-unavailable");
        await post("/api/requests/approve", {
          request_id: rec.request_id, token: token, project: project
        });
      }, "wsdc-btn approve"));
    } else if (status === "APPROVED") {
      const execution = rec.execution || {};
      const state = String(execution.state || "NONE");
      if (state === "AUTHORIZED") {
        say("اجرای محدود مجاز است — مرحله بعدی اجرای برنامه است.");
      } else if (state === "PROPOSED") {
        say("در انتظار تأیید نهایی اجرا — تا تأیید، هیچ کاری اجرا نمیشود.");
        actions.appendChild(button("تأیید اجرای محدود", async function () {
          const p = await post("/api/requests/execution/proposal", {
            request_id: rec.request_id, project: project
          });
          const token = p.proposal && p.proposal.confirm_token;
          if (!token) throw new Error("confirmation-unavailable");
          await post("/api/requests/execution/confirm", {
            request_id: rec.request_id, token: token, project: project
          });
        }, "wsdc-btn approve"));
      } else {
        say("برنامه تأیید شد — آمادهٔ درخواست اجازهٔ اجرای محدود.");
        actions.appendChild(button("درخواست اجازهٔ اجرا", function () {
          return post("/api/requests/execution/proposal", {
            request_id: rec.request_id, project: project
          });
        }));
      }
    } else if (status === "BLOCKED" || status === "REJECTED") {
      say("مسدود: " + status + " — تا رفع مانع، اقدام خودکاری انجام نمیشود.");
    } else {
      say("وضعیت: " + status + " — اقدامی از کاربر لازم نیست.");
    }
  }

  async function refresh() {
    const sel = document.getElementById("projSel");
    const project = sel ? (sel.value || "") : "";
    try {
      const r = await fetch("/api/requests?project=" +
        encodeURIComponent(project), { cache: "no-store" });
      const d = await r.json();
      const list = (d && d.requests) || [];
      render(list[list.length - 1], project);
    } catch (e) {
      clear();
      say("دریافت وضعیت درخواست ممکن نشد.");
    }
  }
  window.AFDecisionCenter = { refresh: refresh, unified: unified };
  refresh();
  const sel = document.getElementById("projSel");
  if (sel) sel.addEventListener("change", refresh);
})();

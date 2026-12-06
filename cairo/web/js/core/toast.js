// toast.js - toast notifications
import { el } from "./util.js";

const container = el("div", { class: "toast-container", id: "toast-container" });
document.body.appendChild(container);

export function toast(message, kind = "info", duration = 4000) {
  const node = el("div", { class: `toast toast--${kind}` }, message);
  container.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateX(20px)";
    setTimeout(() => node.remove(), 200);
  }, duration);
}

export function toastOk(msg, d) { toast(msg, "ok", d); }
export function toastWarn(msg, d) { toast(msg, "warn", d); }
export function toastErr(msg, d) { toast(msg, "err", d); }
export function toastInfo(msg, d) { toast(msg, "info", d); }
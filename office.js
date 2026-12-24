"use strict";
// shared by Sheets and Slides: the key, requests, download and import
const $ = s => document.querySelector(s), key = localStorage.getItem("key") || "";
const note = s => $("#note").textContent = s;
const safely = fn => (...a) => fn(...a).catch(e => note("⚠ " + e.message));
for (const a of document.querySelectorAll("a.home")) a.href = "/#" + key;

async function api(path, body, binary) {
  const r = await fetch(path, {method: "POST", headers: {"X-Key": key}, body: JSON.stringify(body)});
  if (!r.ok) throw new Error((await r.json()).error);
  return binary ? r.blob() : r.json();
}
function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
}
async function importFile(file) {
  const r = await fetch("/api/upload", {method: "POST", headers: {"X-Key": key, "X-Name": encodeURIComponent(file.name)}, body: file});
  const saved = await r.json();
  if (!r.ok) throw new Error(saved.error);
  const item = await api("/api/office/import", {file: saved.file});
  location.href = {sheet: "/sheets", deck: "/slides", doc: "/docs"}[item.kind] + "#" + encodeURIComponent(item.name);
  if (location.pathname === {sheet: "/sheets", deck: "/slides", doc: "/docs"}[item.kind]) location.reload();
}
if ($("#import")) $("#import").onchange = safely(async e => importFile(e.target.files[0]));
async function listItems(kind, current) {
  const {names} = await api("/api/office/list", {kind});
  $("#list").replaceChildren(new Option("— new —", ""), ...names.map(n => new Option(n, n)));
  $("#list").value = current || "";
  return names;
}
// a new title must not silently replace another file
function mayReplace(names, title) {
  const slug = title.toLowerCase().replace(/[^\p{L}\p{N}_-]+/gu, "-").replace(/^-+|-+$/g, "");
  return title === $("#list").value || !names.includes(slug) || confirm("Replace the one with that name?");
}

document.getElementById("f").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await fetch("/api/login", {method: "POST", headers: {"Content-Type": "application/json", "X-Kenari": "1"},
    body: JSON.stringify({token: document.getElementById("tok").value})});
  if (r.ok) { location.href = "/"; return; }
  const j = await r.json().catch(() => ({}));
  document.getElementById("err").textContent = j.error === "too many attempts" ? "Too many attempts. Wait a second and try again." : "That token was not accepted. Check it and try again.";
});

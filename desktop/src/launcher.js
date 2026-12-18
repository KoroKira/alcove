const input = document.getElementById("server");
input.value = localStorage.getItem("alcove-server") || input.value;
document.getElementById("go").addEventListener("click", () => {
  try {
    const url = new URL(input.value);
    if (!["https:", "http:"].includes(url.protocol)) throw new Error("protocol");
    localStorage.setItem("alcove-server", url.origin);
    location.href = url.origin;
  } catch {
    document.getElementById("err").textContent = "URL invalide";
  }
});

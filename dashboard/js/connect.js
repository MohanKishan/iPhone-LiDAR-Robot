// The dialog that helps the phone find this computer.
const $ = (id) => document.getElementById(id);

export async function openConnect() {
  const dialog = $("connect");
  const [main, other] = [$("connect-address"), $("connect-other")];
  other.textContent = "";
  $("qr").hidden = true;
  dialog.showModal();
  try {
    const { addresses, needs_token } = await (await fetch("/api/connect")).json();
    if (!addresses.length) {
      main.textContent = "This computer is not on a network";
      return;
    }
    main.textContent = addresses[0];
    $("qr").src = `/api/connect-qr?${Date.now()}`; // the address changes with the network
    $("qr").hidden = false;
    const notes = [];
    if (addresses.length > 1) notes.push(`If that does not work, try ${addresses.slice(1).join(" or ")}.`);
    if (needs_token) notes.push("The server also asks for its access token.");
    other.textContent = notes.join(" ");
  } catch {
    main.textContent = "The server does not answer";
  }
}
$("connect-open").onclick = openConnect;
$("connect").onclick = (e) => { if (e.target === $("connect")) $("connect").close(); };

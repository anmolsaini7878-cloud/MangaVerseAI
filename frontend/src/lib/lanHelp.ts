// Settings → Devices: how to connect a phone, and what to do when it does not work.
// Written after a real first try with a phone hotspot (30 Dec). Addresses and
// the port are always the app's own; no address or PIN is ever written here.

/** The name of the firewall rule in the instructions (made by the person, never by the app). */
export const FIREWALL_RULE = "MangaVerseAI LAN Frontend";

export const phoneUrl = (address: string, port: string) => `http://${address}:${port}`;

/** What the panel says about the phone address: `listening` is null when it could not be checked. */
export type LanState = "off" | "restart" | "no-network" | "ready" | "unknown";
export function lanState(s: { enabled: boolean; addresses: string[]; listening?: boolean | null }): LanState {
  if (!s.enabled) return "off";
  if (!s.addresses.length) return "no-network";
  return s.listening === true ? "ready" : s.listening === false ? "restart" : "unknown";
}

export const START_COMMAND = "powershell -ExecutionPolicy Bypass -File .\\RUN_MANGAVERSE.ps1 -Lan";
export const allowCommand = (port: string) =>
  `New-NetFirewallRule -DisplayName "${FIREWALL_RULE}" -Direction Inbound -Action Allow -Protocol TCP -LocalPort ${port} -Profile Private -RemoteAddress LocalSubnet`;
export const removeCommand = `Remove-NetFirewallRule -DisplayName "${FIREWALL_RULE}"`;

export interface Step { title: string; text: string; code?: string }
export function connectSteps(url: string | null): Step[] {
  return [
    { title: "Start LAN mode on this computer.", text: "Tick the box above; without it phones are refused. Then close MangaVerse and start it again, as usual or from its folder with:", code: START_COMMAND },
    { title: "Put the phone and this computer on the same network.", text: "The same Wi-Fi, or this computer connected to the phone's own hotspot. Both ways work." },
    { title: "Find the phone address.", text: url ? "It is shown above, and in the start window as “Phone/tablet URL”:" : "It is shown above once LAN mode is on, and in the start window as “Phone/tablet URL”.", code: url ?? undefined },
    { title: "The numbers in it are this computer's address.", text: "They are not the phone's address and not the router's. They can change when you reconnect." },
    { title: "Open that address in Chrome on the phone.", text: "Type it in the address bar exactly as shown, with http:// at the start. The pairing screen opens." },
    { title: "Get the pairing PIN here.", text: "It has 8 digits and is shown on this computer only, in Settings → Devices. Is there none? Press “Generate new PIN”." },
    { title: "Enter the PIN on the phone's pairing screen.", text: "Each phone or tablet does this once; after that the address is enough." },
    { title: "The PIN does not belong in the address.", text: "Type it only into the box on the pairing screen." },
    { title: "Leave this computer on.", text: "MangaVerse runs here. When the computer sleeps or MangaVerse is closed, the phone cannot reach it." },
  ];
}

export interface Problem { id: string; title: string; tips: string[]; code?: string[] }
/** Every way it failed, or can fail, with what helps. Protection is never switched off as a whole. */
export function lanProblems(port: string): Problem[] {
  return [
    { id: "unreachable", title: "“This site can't be reached”", tips: [
      "Compare the address on the phone with the one shown above, digit by digit. It starts with http:// and ends with :" + port + ".",
      "Check that both devices are on the same network and that MangaVerse is running on this computer.",
      "Chrome shows a code under the message. Look for that code in this list.",
    ] },
    { id: "refused", title: "ERR_CONNECTION_REFUSED", tips: [
      "The phone found a device, but MangaVerse does not answer there. Most often LAN mode is not running yet: close MangaVerse and start it again after ticking the box.",
      "Or the address belongs to another device. Use this computer's address, not the hotspot's or router's.",
    ] },
    { id: "timeout", title: "ERR_CONNECTION_TIMED_OUT", tips: [
      "Something drops the connection without an answer. Go through these three below, in this order: Windows Firewall, Public network, hotspot.",
    ] },
    { id: "interrupted", title: "“Your connection was interrupted”", tips: [
      "The network changed while the page was loading, for example from Wi-Fi to mobile data. Wait until the phone is connected again, then reload.",
      "If the phone says “no internet, stay connected?”, choose to stay connected.",
    ] },
    { id: "no-pairing", title: "The pairing screen does not open", tips: [
      "“Access from other devices is turned off”: tick the box above on this computer, then reload on the phone.",
      "The app opens without asking: this phone is already paired. Nothing is wrong.",
      "A search page opens: the address was typed without http://.",
    ] },
    { id: "pin-missing", title: "I cannot see the pairing PIN", tips: [
      "The PIN is shown once and only a fingerprint of it is stored, so it is gone after this page is reloaded. Press “Generate new PIN” above.",
      "It is never shown on the phone. Phones that are already paired stay paired.",
    ] },
    { id: "pin-wrong", title: "The PIN is not accepted", tips: [
      "Only the newest PIN counts. Generate a new one and type its 8 digits.",
      "After 8 wrong tries the phone has to wait 10 minutes.",
    ] },
    { id: "firewall", title: "Windows Firewall blocks Node.js", tips: [
      "MangaVerse's web page is served by Node.js. When Windows asks, allow it for Private networks only. Leave Public unticked.",
      "No question appeared, or “Cancel” was pressed: open Windows Security → Firewall & network protection → Allow an app through firewall → Change settings, and tick Private for Node.js. If Node.js is listed twice, do it for both.",
      "Or allow only this app's port, for this network only. Open PowerShell with “Run as administrator” and enter the first line. The second line takes it back.",
      "Leave the firewall itself switched on.",
    ], code: [allowCommand(port), removeCommand] },
    { id: "public", title: "The network is “Public” instead of “Private”", tips: [
      "Windows hides this computer from others in a Public network. For your own Wi-Fi or hotspot: Windows Settings → Network & internet → Wi-Fi → properties of the network → Private network.",
      "Do this only at home or with your own hotspot. In a café, hotel or school leave it Public and do not use LAN mode.",
    ] },
    { id: "security", title: "A VPN or security program is in the way", tips: [
      "Disconnect the VPN on both devices while you connect, or switch on “allow local network” (LAN access) in it.",
      "Some security programs have a firewall of their own. Mark this network as trusted or home there, or allow Node.js for it. Leave the protection switched on.",
    ] },
    { id: "hotspot", title: "The phone's hotspot does not let it reach the computer", tips: [
      "Some phones and guest networks keep devices apart. Look for “AP isolation” or “client isolation” in the hotspot or router settings.",
      "Switch the hotspot off and on, reconnect the computer, and use the new address shown above.",
      "If it still does not work, use an ordinary home Wi-Fi, or make the hotspot with another phone.",
    ] },
    { id: "different", title: "Phone and computer are on different networks", tips: [
      "Compare the network name in the Wi-Fi settings of both. A guest network is a different network, and so is mobile data.",
      "With the phone's hotspot, the computer must be connected to that hotspot.",
    ] },
    { id: "address", title: "The address changed, or which one is right?", tips: [
      "After reconnecting, this computer can get a new address. The one shown above is always the current one; reload this page to see it.",
      "To check it yourself, enter ipconfig in PowerShell and look under “Wi-Fi”. “IPv4 Address” is this computer. “Default Gateway” is the router, or the phone that makes the hotspot. The gateway does not open MangaVerse.",
    ] },
  ];
}

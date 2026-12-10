// ludodex-worker.js — Worker Cloudflare pour les pages Web exportées par Ludodex.
//
// Deux services, indépendants :
//
//   1. Proxy des prix (export Web de la liste de souhaits) : GET /?url=<adresse>
//      Steam et GOG refusent les requêtes venues d'une autre page (CORS) ; ce proxy ne relaie QUE leurs
//      adresses de prix, en GET, sans cookies. Adresse à donner à l'export : https://<worker>/?url={url}
//
//   2. Pages « en direct » (exports Web de la rétrospective, de la bibliothèque, des succès, des souhaits et des speedruns) :
//      GET /live, /library, /achievements, /wishlist, /speedrun et PUT sur les mêmes adresses.
//      Ludodex publie (PUT, jeton secret) : le jeu en cours et la rétrospective (/live), la bibliothèque avec
//      l'état installé ou non de chaque jeu (/library), les succès (/achievements), la liste de souhaits (/wishlist), les speedruns (/speedrun) ; la page exportée
//      relit (GET, public). Chaque page n'est « en direct » que si son export a choisi le Worker : elles sont
//      indépendantes. Nécessite un espace KV lié sous le nom LIVE et un secret LIVE_TOKEN.
//      ⚠ Ce que Ludodex publie (jeu en cours, temps de jeu, noms de jeux, succès, souhaits) est lisible par
//      quiconque connaît l'adresse du Worker.
//
// Déploiement (gratuit) : https://dash.cloudflare.com → Workers & Pages → Create → Worker, coller ce fichier,
// Deploy. Pour la rétrospective en plus : Storage & Databases → KV → créer un espace ; dans le Worker,
// Settings → Bindings → KV namespace, nom de variable LIVE ; Settings → Variables and Secrets → secret
// LIVE_TOKEN (une longue chaîne aléatoire, à recopier dans Ludodex, à l'export Web de la rétrospective, de la
// bibliothèque, des succès ou des souhaits : le même Worker et le même jeton servent à tous).
const ALLOWED = [
  /^https:\/\/store\.steampowered\.com\/api\/appdetails\?/,
  /^https:\/\/api\.gog\.com\/products\/\d+\/prices\?/,
];
const CORS = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, OPTIONS" };
const MAX_LIVE_BYTES = 5 * 1024 * 1024;
// canal (chemin) → valeur renvoyée tant que Ludodex n'a rien publié
const CHANNELS = { "/live": '{"now":null,"retro":{}}', "/library": "null", "/achievements": "null", "/wishlist": "null",
                   "/speedrun": "null" };

function reply(body, status = 200, type = "text/plain; charset=utf-8", extra = {}) {
  return new Response(body, { status, headers: { ...CORS, "Content-Type": type, ...extra } });
}

// Comparaison à durée constante : le temps de réponse ne renseigne pas sur le jeton.
function sameSecret(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || !b) return false;
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i++) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

async function live(request, env, path) {
  if (!env.LIVE) return reply("KV namespace LIVE not bound", 501);
  const key = path.slice(1);               // « live », « library », « achievements », « wishlist » ou « speedrun »
  if (request.method === "GET") {
    const v = await env.LIVE.get(key);
    return reply(v || CHANNELS[path], 200, "application/json; charset=utf-8",
                 { "Cache-Control": "no-store" });
  }
  if (request.method === "PUT") {
    const auth = request.headers.get("Authorization") || "";
    if (!sameSecret(auth.replace(/^Bearer /, ""), env.LIVE_TOKEN)) return reply("Unauthorized", 401);
    const text = await request.text();
    if (text.length > MAX_LIVE_BYTES) return reply("Too large", 413);
    try { JSON.parse(text); } catch (_) { return reply("Invalid JSON", 400); }
    await env.LIVE.put(key, text);
    return reply("OK");
  }
  return reply("Method not allowed", 405);
}

async function proxy(request) {
  if (request.method !== "GET") return reply("Method not allowed", 405);
  const target = new URL(request.url).searchParams.get("url") || "";
  if (!ALLOWED.some(re => re.test(target))) return reply("Forbidden", 403);
  const r = await fetch(target, { headers: { "User-Agent": "Mozilla/5.0", "Accept": "application/json" },
                                  cf: { cacheTtl: 3600, cacheEverything: true } });
  return new Response(r.body, { status: r.status, headers: {
    ...CORS, "Content-Type": r.headers.get("Content-Type") || "application/json" } });
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") return new Response(null, { headers: CORS });
    const path = new URL(request.url).pathname;
    return path in CHANNELS ? live(request, env, path) : proxy(request);
  },
};

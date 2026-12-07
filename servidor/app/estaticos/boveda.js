/* MASupport — bóveda de contraseñas (0.24.0). Todo el cifrado ocurre AQUÍ, en el navegador (WebCrypto):
   - frase de la bóveda → PBKDF2-SHA256 (sal aleatoria, ≥ 600 000 vueltas) → clave que envuelve (AES-GCM 256)
   - clave de datos (AES-GCM 256, aleatoria) envuelta con la anterior: es lo único que guarda el servidor, junto con la sal
   - cada entrada: JSON {u, p, url, n} cifrado con la clave de datos (iv aleatorio de 12 bytes) → base64(iv || cifrado)
   La frase y las contraseñas en claro nunca salen de esta página. La clave de datos vive solo en memoria y se olvida al
   cerrar con el candado, al salir de la página o tras 5 minutos sin tocar nada.
   Sin código en línea (CSP) y sin innerHTML con datos: todo se pinta con textContent. */
(function () {
  "use strict";
  const raiz = document.getElementById("boveda");
  if (!raiz) return;
  const csrf = () => (document.querySelector('meta[name="csrf"]') || {}).content || "";
  const $ = (id) => document.getElementById(id);
  const enc = new TextEncoder(), dec = new TextDecoder();
  const MIN_FRASE = 12;
  const INACTIVIDAD = 5 * 60 * 1000;
  const ITER = parseInt(raiz.dataset.iteraciones || "600000", 10);
  let clave = null;          // CryptoKey de datos (no exportable) mientras está abierta
  let datos = null;          // respuesta de /boveda/datos
  let temporizador = null;

  // ---- utilidades ----
  const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
  const deB64 = (t) => Uint8Array.from(atob(t), (c) => c.charCodeAt(0));
  function aviso(texto, tipo) {
    const a = $("bv-aviso");
    a.textContent = texto || "";
    a.className = "alerta " + (tipo || "info") + (texto ? "" : " oculto");
  }
  function mostrar(id) {
    ["bv-crear", "bv-abrir", "bv-abierta"].forEach((x) => $(x) && $(x).classList.toggle("oculto", x !== id));
  }
  async function pedir(url, cuerpo) {
    const r = await fetch(url, {
      method: cuerpo === undefined ? "GET" : "POST", credentials: "same-origin",
      headers: Object.assign({ "X-CSRF": csrf() }, cuerpo === undefined ? {} : { "Content-Type": "application/json" }),
      body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
    });
    let j = {};
    try { j = await r.json(); } catch (e) { /* respuesta sin JSON */ }
    if (!r.ok) throw new Error(j.detail || ("Error " + r.status));
    return j;
  }
  async function derivar(frase, sal, iteraciones) {
    const base = await crypto.subtle.importKey("raw", enc.encode(frase), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey({ name: "PBKDF2", salt: sal, iterations: iteraciones, hash: "SHA-256" }, base,
      { name: "AES-GCM", length: 256 }, false, ["wrapKey", "unwrapKey"]);
  }
  async function envolver(datosKey, kek) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const env = await crypto.subtle.wrapKey("raw", datosKey, kek, { name: "AES-GCM", iv });
    const junto = new Uint8Array(12 + env.byteLength); junto.set(iv); junto.set(new Uint8Array(env), 12);
    return b64(junto);
  }
  async function desenvolver(texto, kek, exportable) {
    const junto = deB64(texto);
    return crypto.subtle.unwrapKey("raw", junto.slice(12), kek, { name: "AES-GCM", iv: junto.slice(0, 12) },
      { name: "AES-GCM", length: 256 }, exportable, ["encrypt", "decrypt"]);
  }
  async function cifrar(obj) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const c = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, clave, enc.encode(JSON.stringify(obj)));
    const junto = new Uint8Array(12 + c.byteLength); junto.set(iv); junto.set(new Uint8Array(c), 12);
    return b64(junto);
  }
  async function descifrar(texto) {
    const junto = deB64(texto);
    const p = await crypto.subtle.decrypt({ name: "AES-GCM", iv: junto.slice(0, 12) }, clave, junto.slice(12));
    return JSON.parse(dec.decode(p));
  }
  function generar(n) {
    const letras = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!#$%&*+-=?@_";
    const r = crypto.getRandomValues(new Uint32Array(n || 20));
    return Array.from(r, (x) => letras[x % letras.length]).join("");
  }
  async function copiar(texto, boton) {
    try {
      await navigator.clipboard.writeText(texto);
      const antes = boton.textContent; boton.textContent = "Copiado";
      setTimeout(() => { boton.textContent = antes; }, 1500);
      // A los 30 s se vacía el portapapeles (si el navegador lo permite).
      setTimeout(() => { navigator.clipboard.writeText("").catch(() => {}); }, 30000);
    } catch (e) { aviso("El navegador no deja copiar: selecciona el texto a mano.", "aviso"); }
  }
  // El diálogo propio de la aplicación (nunca confirm() del navegador).
  function confirmar(texto, etiqueta) {
    return new Promise((resolver) => {
      const d = document.getElementById("dialogo-confirmar");
      if (!d) { resolver(true); return; }
      d.querySelector("[data-texto]").textContent = texto;
      const ok = d.querySelector("[data-ok]");
      ok.textContent = etiqueta || "Aceptar";
      ok.onclick = () => { d.close(); resolver(true); };
      d.querySelector("[data-cancelar]").onclick = () => { d.close(); resolver(false); };
      d.showModal();
    });
  }
  function tocar() {
    clearTimeout(temporizador);
    if (clave) temporizador = setTimeout(() => cerrar("Bóveda cerrada tras 5 minutos sin usarla."), INACTIVIDAD);
  }
  function cerrar(texto) {
    clave = null;
    $("bv-lista").replaceChildren();
    cerrarDetalle();
    $("bv-frase").value = "";
    mostrar("bv-abrir");
    aviso(texto || "", "info");
  }

  // ---- carga ----
  async function cargar() {
    aviso("");
    try { datos = await pedir("/boveda/datos"); } catch (e) { aviso(e.message, "peligro"); return; }
    if (!datos.creada) { mostrar("bv-crear"); return; }
    if (clave) { pintar(); mostrar("bv-abierta"); } else { mostrar("bv-abrir"); $("bv-frase").focus(); }
  }

  // ---- crear ----
  $("bv-form-crear") && $("bv-form-crear").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f1 = $("bv-nueva").value, f2 = $("bv-nueva2").value;
    if (f1.length < MIN_FRASE) return aviso(`La frase tiene que tener al menos ${MIN_FRASE} caracteres.`, "aviso");
    if (f1 !== f2) return aviso("Las dos frases no coinciden.", "aviso");
    if (!$("bv-entiendo").checked) return aviso("Marca que entiendes que sin la frase no se puede recuperar nada.", "aviso");
    const boton = e.submitter; boton.disabled = true; aviso("Creando la bóveda…");
    try {
      const sal = crypto.getRandomValues(new Uint8Array(16));
      const kek = await derivar(f1, sal, ITER);
      const datosKey = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt", "decrypt"]);
      await pedir("/boveda/crear", { sal: b64(sal), iteraciones: ITER, clave_envuelta: await envolver(datosKey, kek) });
      $("bv-nueva").value = ""; $("bv-nueva2").value = "";
      datos = await pedir("/boveda/datos");
      clave = await desenvolver(datos.clave_envuelta, kek, false);
      pintar(); mostrar("bv-abierta"); tocar();
      aviso("Bóveda creada. Guarda la frase en un sitio seguro: sin ella no se puede abrir.", "ok");
    } catch (err) { aviso(err.message, "peligro"); } finally { boton.disabled = false; }
  });

  // ---- abrir ----
  $("bv-form-abrir").addEventListener("submit", async (e) => {
    e.preventDefault();
    const boton = e.submitter; boton.disabled = true; aviso("Abriendo…");
    try {
      const kek = await derivar($("bv-frase").value, deB64(datos.sal), datos.iteraciones);
      clave = await desenvolver(datos.clave_envuelta, kek, false);
      $("bv-frase").value = "";
      aviso(""); pintar(); mostrar("bv-abierta"); tocar(); abrirEnlace();
    } catch (err) {
      aviso("La frase no es correcta.", "peligro");
    } finally { boton.disabled = false; }
  });
  $("bv-cerrar") && $("bv-cerrar").addEventListener("click", () => cerrar("Bóveda cerrada."));

  // ---- lista ----
  let soloEquipo = "";  // 0.26.0: lista filtrada por un equipo (enlace desde su ficha)
  function pintar() {
    const q = ($("bv-buscar").value || "").trim().toLowerCase();
    const ul = $("bv-lista");
    ul.replaceChildren();
    const filas = (datos.entradas || []).filter((x) => (!soloEquipo || x.equipo_id === soloEquipo)
                                                  && (!q || (x.titulo + " " + x.vinculo).toLowerCase().includes(q)));
    $("bv-total").textContent = filas.length + (filas.length === 1 ? " entrada" : " entradas") + (soloEquipo ? " de este equipo" : "");
    if (!filas.length) {
      const li = document.createElement("li"); li.className = "mudo"; li.textContent = q ? "Nada con ese texto." : "Aún no hay entradas.";
      ul.append(li); return;
    }
    filas.forEach((x) => {
      const li = document.createElement("li");
      const texto = document.createElement("div"); texto.className = "crece";
      const t = document.createElement("div"); t.className = "partir"; t.textContent = x.titulo;
      const v = document.createElement("div"); v.className = "mudo peq partir"; v.textContent = x.vinculo || "Sin vincular";
      texto.append(t, v);
      const b = document.createElement("button"); b.type = "button"; b.className = "boton p"; b.textContent = "Ver";
      b.addEventListener("click", () => ver(x));
      li.append(texto, b); ul.append(li);
    });
  }
  $("bv-buscar").addEventListener("input", () => { soloEquipo = ""; pintar(); tocar(); });

  // ---- ver / editar ----
  let actual = null, contenido = null;
  function cerrarDetalle() {
    actual = null; contenido = null;
    ["bv-ver", "bv-editar"].forEach((x) => $(x).classList.add("oculto"));
    ["bv-v-usuario", "bv-v-clave", "bv-v-url", "bv-v-notas"].forEach((x) => { $(x).textContent = ""; });
    ["bv-e-usuario", "bv-e-clave", "bv-e-url", "bv-e-notas", "bv-e-titulo"].forEach((x) => { $(x).value = ""; });
  }
  async function ver(x) {
    tocar(); cerrarDetalle();
    try {
      const r = await pedir(`/boveda/entradas/${x.id}/abrir`, {});
      contenido = await descifrar(r.cifrado);
    } catch (err) { return aviso(err.message === "OperationError" ? "No se puede descifrar esta entrada." : err.message, "peligro"); }
    actual = x;
    $("bv-v-titulo").textContent = x.titulo;
    $("bv-v-vinculo").textContent = x.vinculo || "";
    $("bv-v-usuario").textContent = contenido.u || "—";
    $("bv-v-clave").textContent = contenido.p ? "••••••••••" : "—";
    $("bv-v-clave").dataset.oculta = "1";
    $("bv-v-url").textContent = contenido.url || "—";
    $("bv-v-notas").textContent = contenido.n || "";
    $("bv-ver").classList.remove("oculto");
    $("bv-ver").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  $("bv-mostrar").addEventListener("click", () => {
    tocar();
    const c = $("bv-v-clave");
    if (!contenido || !contenido.p) return;
    const oculta = c.dataset.oculta === "1";
    c.textContent = oculta ? contenido.p : "••••••••••"; c.dataset.oculta = oculta ? "0" : "1";
    $("bv-mostrar").textContent = oculta ? "Ocultar" : "Mostrar";
  });
  $("bv-copiar-u").addEventListener("click", (e) => { tocar(); if (contenido) copiar(contenido.u || "", e.currentTarget); });
  $("bv-copiar-p").addEventListener("click", (e) => { tocar(); if (contenido) copiar(contenido.p || "", e.currentTarget); });
  $("bv-v-cerrar").addEventListener("click", cerrarDetalle);

  function editar(x, c, pre) {
    tocar(); $("bv-ver").classList.add("oculto"); $("bv-editar").classList.remove("oculto");
    actual = x;
    $("bv-e-cab").textContent = x ? "Cambiar la entrada" : "Nueva entrada";
    $("bv-e-titulo").value = x ? x.titulo : (pre && pre.titulo) || "";
    $("bv-e-cuenta").value = x ? x.cuenta_id : (pre && pre.cuenta_id) || "";
    $("bv-e-equipo").value = x ? x.equipo_id : (pre && pre.equipo_id) || "";
    if ($("bv-e-sede")) $("bv-e-sede").value = x ? x.sede_id : "";
    $("bv-e-usuario").value = (c && c.u) || (pre && pre.usuario) || "";
    $("bv-e-clave").value = (c && c.p) || "";
    $("bv-e-url").value = (c && c.url) || "";
    $("bv-e-notas").value = (c && c.n) || "";
    $("bv-e-borrar").classList.toggle("oculto", !x);
    $("bv-e-titulo").focus();
  }
  $("bv-nueva-entrada").addEventListener("click", () => editar(null, null));
  $("bv-v-editar").addEventListener("click", () => editar(actual, contenido));
  $("bv-generar").addEventListener("click", () => { $("bv-e-clave").value = generar(20); $("bv-e-clave").type = "text"; tocar(); });
  $("bv-e-ver").addEventListener("click", () => { const i = $("bv-e-clave"); i.type = i.type === "password" ? "text" : "password"; });
  $("bv-e-cancelar").addEventListener("click", cerrarDetalle);
  // Al elegir una cuenta sin título, el título sale de ella.
  $("bv-e-cuenta").addEventListener("change", (e) => {
    const op = e.target.selectedOptions[0];
    if (op && op.value && !$("bv-e-titulo").value) $("bv-e-titulo").value = op.textContent.trim();
    if (op && op.dataset.usuario && !$("bv-e-usuario").value) $("bv-e-usuario").value = op.dataset.usuario;
  });
  $("bv-form-entrada").addEventListener("submit", async (e) => {
    e.preventDefault(); tocar();
    const titulo = $("bv-e-titulo").value.trim();
    if (!titulo) return aviso("Escribe un título.", "aviso");
    const boton = e.submitter; boton.disabled = true;
    try {
      const cuerpo = {
        titulo, cuenta_id: $("bv-e-cuenta").value, equipo_id: $("bv-e-equipo").value, sede_id: $("bv-e-sede") ? $("bv-e-sede").value : "",
        cifrado: await cifrar({ u: $("bv-e-usuario").value, p: $("bv-e-clave").value, url: $("bv-e-url").value, n: $("bv-e-notas").value }),
      };
      await pedir(actual ? `/boveda/entradas/${actual.id}` : "/boveda/entradas", cuerpo);
      cerrarDetalle();
      datos = await pedir("/boveda/datos"); pintar();
      aviso("Guardado.", "ok");
    } catch (err) { aviso(err.message, "peligro"); } finally { boton.disabled = false; }
  });
  $("bv-e-borrar").addEventListener("click", async () => {
    if (!actual) return;
    const ok = await confirmar(`Se borrará «${actual.titulo}» de la bóveda. No se puede deshacer.`, "Borrar");
    if (!ok) return;
    try {
      await pedir(`/boveda/entradas/${actual.id}/borrar`, {});
      cerrarDetalle(); datos = await pedir("/boveda/datos"); pintar(); aviso("Entrada borrada.", "ok");
    } catch (err) { aviso(err.message, "peligro"); }
  });

  // ---- cambiar la frase (administrador): misma clave de datos envuelta con la nueva ----
  $("bv-form-frase") && $("bv-form-frase").addEventListener("submit", async (e) => {
    e.preventDefault(); tocar();
    const vieja = $("bv-f-vieja").value, f1 = $("bv-f-nueva").value, f2 = $("bv-f-nueva2").value;
    if (f1.length < MIN_FRASE) return aviso(`La frase nueva tiene que tener al menos ${MIN_FRASE} caracteres.`, "aviso");
    if (f1 !== f2) return aviso("Las dos frases nuevas no coinciden.", "aviso");
    const boton = e.submitter; boton.disabled = true; aviso("Cambiando la frase…");
    try {
      let exportable;
      try { exportable = await desenvolver(datos.clave_envuelta, await derivar(vieja, deB64(datos.sal), datos.iteraciones), true); }
      catch (err) { throw new Error("La frase actual no es correcta."); }
      const sal = crypto.getRandomValues(new Uint8Array(16));
      await pedir("/boveda/frase", { sal: b64(sal), iteraciones: ITER, clave_envuelta: await envolver(exportable, await derivar(f1, sal, ITER)) });
      ["bv-f-vieja", "bv-f-nueva", "bv-f-nueva2"].forEach((x) => { $(x).value = ""; });
      datos = await pedir("/boveda/datos");
      aviso("Frase cambiada. Las entradas siguen igual.", "ok");
    } catch (err) { aviso(err.message, "peligro"); } finally { boton.disabled = false; }
  });

  // ---- enlace desde Cuentas o un equipo: /boveda?cuenta=… abre su entrada o prepara una nueva ----
  function abrirEnlace() {
    const cuenta = raiz.dataset.cuenta, equipo = raiz.dataset.equipo, entrada = raiz.dataset.entrada;
    if (entrada) {  // 0.26.0: una entrada concreta (desde «Accesos» de la ficha del equipo)
      const y = (datos.entradas || []).find((e) => e.id === entrada);
      if (y) { ver(y); return; }
    }
    if (!cuenta && !equipo) return;
    const delEquipo = equipo ? (datos.entradas || []).filter((e) => e.equipo_id === equipo) : [];
    if (equipo && delEquipo.length > 1 && raiz.dataset.nueva !== "1") {
      // Varias del mismo equipo: la lista enseña solo las suyas (escribir en el buscador vuelve a todas).
      soloEquipo = equipo; pintar();
      return;
    }
    const x = raiz.dataset.nueva === "1" ? null
      : (datos.entradas || []).find((e) => (cuenta && e.cuenta_id === cuenta) || (equipo && e.equipo_id === equipo));
    if (x) { ver(x); return; }
    const op = cuenta ? document.querySelector(`#bv-e-cuenta option[value="${CSS.escape(cuenta)}"]`) : null;
    editar(null, null, { cuenta_id: cuenta || "", equipo_id: equipo || "", titulo: op ? op.textContent.trim() : "",
                         usuario: op ? (op.dataset.usuario || "") : "" });
  }

  document.addEventListener("visibilitychange", () => { if (document.hidden && clave) tocar(); });
  window.addEventListener("pagehide", () => { clave = null; });
  ["click", "keydown"].forEach((ev) => raiz.addEventListener(ev, tocar));
  if (!window.crypto || !crypto.subtle) {
    aviso("Este navegador no permite cifrar en la página (hace falta HTTPS y un navegador actual).", "peligro");
    return;
  }
  cargar();
})();

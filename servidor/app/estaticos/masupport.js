/* MASupport — comportamiento de las páginas (sin scripts en línea: la CSP solo permite este archivo y htmx). */
(function () {
  "use strict";
  const csrf = () => (document.querySelector('meta[name="csrf"]') || {}).content || "";

  // htmx: token CSRF en cada petición y sin estilos en línea (CSP)
  document.addEventListener("htmx:configRequest", (e) => { e.detail.headers["X-CSRF"] = csrf(); });

  // ---- Menú lateral en el móvil ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-menu]");
    if (b) { document.body.classList.toggle("menu-abierto"); return; }
    if (e.target.closest(".velo-menu")) document.body.classList.remove("menu-abierto");
  });

  // ---- Mostrar/ocultar (filtros en el móvil, campana, menús) ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-alternar]");
    if (b) {
      const obj = document.getElementById(b.dataset.alternar);
      if (obj) { obj.classList.toggle(b.dataset.clase || "oculto"); e.preventDefault(); }
      return;
    }
    // Clic fuera: cierra las listas desplegables abiertas
    document.querySelectorAll("[data-cierra-fuera]:not(.oculto)").forEach((el) => {
      if (!el.contains(e.target) && !e.target.closest("[data-alternar='" + el.id + "']")) el.classList.add("oculto");
    });
  });

  // ---- Marcar o desmarcar todas las casillas de una sección (Administración › Doble factor) ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-marcar-todos]");
    if (!b) return;
    const zona = document.getElementById(b.dataset.marcarTodos);
    if (zona) zona.querySelectorAll("input[type=checkbox]:not(:disabled)").forEach((c) => { c.checked = b.dataset.valor === "1"; });
  });

  // ---- Nombre del archivo elegido junto a un botón propio (Mi perfil › Foto) ----
  document.addEventListener("change", (e) => {
    const i = e.target.closest("[data-muestra-nombre]");
    const destino = i && document.getElementById(i.dataset.muestraNombre);
    if (destino) destino.textContent = i.files && i.files[0] ? i.files[0].name : (i.dataset.vacio ?? "Ninguna elegida");
  });

  // ---- Confirmación con diálogo propio (nunca confirm() del navegador) ----
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (!f.dataset.confirmar || f.dataset.confirmado) return;
    e.preventDefault();
    const d = document.getElementById("dialogo-confirmar");
    if (!d) { f.dataset.confirmado = "1"; f.requestSubmit(); return; }
    d.querySelector("[data-texto]").textContent = f.dataset.confirmar;
    const ok = d.querySelector("[data-ok]");
    ok.textContent = f.dataset.boton || "Aceptar";
    ok.onclick = () => { d.close(); f.dataset.confirmado = "1"; f.requestSubmit(); };
    d.querySelector("[data-cancelar]").onclick = () => d.close();
    d.showModal();
  });

  // ---- Diálogos: abrir con data-abrir-dialogo="id" ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-abrir-dialogo]");
    if (b) { const d = document.getElementById(b.dataset.abrirDialogo); if (d) { d.showModal(); e.preventDefault(); } }
    const c = e.target.closest("[data-cerrar-dialogo]");
    if (c) { const d = c.closest("dialog"); if (d) d.close(); }
  });

  // ---- Plegar o desplegar una columna (filtros de Tickets, columna derecha de la ficha) y recordarlo en el servidor ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-plegar]");
    if (!b) return;
    const obj = document.getElementById(b.dataset.plegar);
    if (!obj) return;
    e.preventDefault();
    const plegado = obj.classList.toggle(b.dataset.clase || "plegado");
    const datos = new FormData();
    datos.append("csrf", csrf());
    datos.append("clave", b.dataset.clave || "");
    datos.append("valor", plegado ? "1" : "0");
    fetch("/perfil/preferencias", { method: "POST", body: datos, headers: { "X-CSRF": csrf() } }).catch(() => {});
  });

  // ---- Organizar el panel: subir o bajar apartados y, al guardar, el orden y los ocultos van en campos ocultos ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-mover]");
    if (!b) return;
    const li = b.closest("li");
    if (!li) return;
    if (b.dataset.mover === "-1" && li.previousElementSibling) li.parentNode.insertBefore(li, li.previousElementSibling);
    else if (b.dataset.mover === "1" && li.nextElementSibling) li.parentNode.insertBefore(li.nextElementSibling, li);
    b.focus();
  });
  document.addEventListener("submit", (e) => {
    const f = e.target.closest("[data-orden-form]");
    if (!f) return;
    const filas = [...f.querySelectorAll("li[data-id]")];
    f.elements.orden.value = filas.map((li) => li.dataset.id).join(",");
    f.elements.ocultos.value = filas.filter((li) => !li.querySelector("[data-visible]").checked).map((li) => li.dataset.id).join(",");
  });

  // ---- Administración › Ajustes › Numeración: vista previa del primer código, el último y el siguiente nuevo ----
  function vistaNumeracion(f) {
    const pre = (f.elements.prefijo.value || "").trim() || "#";
    const dig = Math.max(1, Math.min(8, parseInt(f.elements.digitos.value, 10) || 1));
    const ini = Math.max(1, parseInt(f.elements.inicio.value, 10) || 1);
    const cod = (n) => pre + String(n).padStart(dig, "0");
    f.querySelectorAll("[data-vista]").forEach((el) => {
      el.textContent = cod(ini + (el.dataset.vista === "primero" ? 0 : parseInt(el.dataset.total || "0", 10)));
    });
  }
  document.querySelectorAll("[data-vista-numeracion]").forEach(vistaNumeracion);
  document.addEventListener("input", (e) => { const f = e.target.closest("[data-vista-numeracion]"); if (f) vistaNumeracion(f); });

  // ---- Copiar al portapapeles: data-copiar="id del campo" ----
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copiar]");
    if (!b) return;
    const campo = document.getElementById(b.dataset.copiar);
    if (!campo) return;
    campo.select();
    try { await navigator.clipboard.writeText(campo.value); } catch { document.execCommand("copy"); }
    b.textContent = "Copiado";
  });

  // ---- Filas que abren su ficha (data-href) ----
  document.addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-href]");
    if (!tr || e.target.closest("a, button, input, select, label, form, details")) return;
    window.location = tr.dataset.href;
  });

  // ---- Menú de asignar (macro asignador): solo uno abierto y se cierra al pulsar fuera ----
  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.asignador[open]").forEach((d) => { if (!d.contains(e.target)) d.removeAttribute("open"); });
  });

  // ---- Filtros: al cambiar una casilla se envía el formulario ----
  document.addEventListener("change", (e) => {
    const f = e.target.closest("form[data-auto]");
    if (f && e.target.matches("input, select") && !e.target.matches("[data-arbol-buscar]")) f.requestSubmit();
  });

  // ---- Tablas: ordenar por columna y ajustar el ancho arrastrando el borde ----
  function valorCelda(td) {
    const v = td.dataset.valor !== undefined ? td.dataset.valor : td.textContent.trim();
    const n = v.replace(/\./g, "").replace(",", ".");
    return /^-?\d+(\.\d+)?$/.test(n) ? parseFloat(n) : v.toLowerCase();
  }
  function prepararTabla(t) {
    if (t.dataset.lista) return;
    t.dataset.lista = "1";
    t.querySelectorAll("thead th").forEach((th, i) => {
      if (th.dataset.ordenar === "no") return;
      th.classList.add("ordenable");
      const tirador = document.createElement("span");
      tirador.className = "tirador";
      th.appendChild(tirador);
      tirador.addEventListener("mousedown", (ev) => {
        ev.preventDefault(); ev.stopPropagation();
        const x0 = ev.pageX, w0 = th.offsetWidth;
        const mover = (m) => { th.style.width = Math.max(50, w0 + m.pageX - x0) + "px"; th.style.minWidth = th.style.width; };
        const soltar = () => { document.removeEventListener("mousemove", mover); document.removeEventListener("mouseup", soltar); };
        document.addEventListener("mousemove", mover); document.addEventListener("mouseup", soltar);
      });
      th.addEventListener("click", (ev) => {
        if (ev.target === tirador) return;
        const asc = !th.classList.contains("asc");
        t.querySelectorAll("thead th").forEach((o) => o.classList.remove("asc", "desc"));
        th.classList.add(asc ? "asc" : "desc");
        const cuerpo = t.tBodies[0];
        const filas = Array.from(cuerpo.rows).filter((r) => r.cells.length > i);
        filas.sort((a, b) => {
          const x = valorCelda(a.cells[i]), y = valorCelda(b.cells[i]);
          return (x > y ? 1 : x < y ? -1 : 0) * (asc ? 1 : -1);
        });
        filas.forEach((r) => cuerpo.appendChild(r));
      });
    });
  }
  const prepararTodo = (raiz) => {
    raiz.querySelectorAll("table.tabla").forEach(prepararTabla);
    raiz.querySelectorAll("canvas.firma").forEach(prepararFirma);
    raiz.querySelectorAll("[data-agenda]").forEach(prepararAgenda);
  };

  // ---- Cronómetro de la cabecera (cuenta en vivo) ----
  function tic() {
    document.querySelectorAll("[data-desde]").forEach((el) => {
      const s = Math.max(0, Math.floor(Date.now() / 1000 - parseInt(el.dataset.desde, 10) + parseInt(el.dataset.base || "0", 10)));
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
      el.textContent = (h ? h + ":" + String(m).padStart(2, "0") : String(m)) + ":" + String(x).padStart(2, "0");
    });
  }
  setInterval(tic, 1000);

  // ---- Reloj de jornada compacto: pulsar el reloj muestra u oculta el tiempo (se recuerda en este navegador) ----
  function leerPreferencia(clave) { try { return localStorage.getItem(clave); } catch (e) { return null; } }
  function guardarPreferencia(clave, valor) { try { localStorage.setItem(clave, valor); } catch (e) { /* sin almacenamiento */ } }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-fichaje-tiempo]");
    if (!b) return;
    const caja = b.closest(".fichaje-cab");
    guardarPreferencia("mas_jornada_tiempo", caja.classList.toggle("con-tiempo") ? "1" : "0");
  });
  document.addEventListener("DOMContentLoaded", () => {
    if (leerPreferencia("mas_jornada_tiempo") === "1") document.querySelectorAll(".fichaje-cab").forEach((c) => c.classList.add("con-tiempo"));
  });

  // ---- Firma del parte (dedo o ratón) ----
  function prepararFirma(c) {
    if (c.dataset.lista) return;
    c.dataset.lista = "1";
    const campo = document.getElementById(c.dataset.campo);
    const ctx = c.getContext("2d");
    const ajustar = () => {
      const r = c.getBoundingClientRect();
      c.width = r.width * 2; c.height = r.height * 2;
      ctx.scale(2, 2); ctx.lineWidth = 2.2; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#0f172a";
    };
    ajustar();
    let pintando = false, hay = false;
    const pos = (e) => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    c.addEventListener("pointerdown", (e) => { pintando = true; c.setPointerCapture(e.pointerId); const [x, y] = pos(e); ctx.beginPath(); ctx.moveTo(x, y); });
    c.addEventListener("pointermove", (e) => { if (!pintando) return; const [x, y] = pos(e); ctx.lineTo(x, y); ctx.stroke(); hay = true; });
    const fin = () => { if (!pintando) return; pintando = false; if (hay && campo) campo.value = c.toDataURL("image/png"); };
    c.addEventListener("pointerup", fin); c.addEventListener("pointercancel", fin);
    const borrar = document.querySelector("[data-borrar-firma='" + c.id + "']");
    if (borrar) borrar.addEventListener("click", (e) => { e.preventDefault(); ctx.clearRect(0, 0, c.width, c.height); hay = false; if (campo) campo.value = ""; });
  }

  // ---- Agenda: arrastrar una cita a otro día o a otro técnico ----
  function prepararAgenda(raiz) {
    if (raiz.dataset.lista) return;
    raiz.dataset.lista = "1";
    raiz.addEventListener("dragstart", (e) => {
      const c = e.target.closest("[data-cita]");
      if (c) { e.dataTransfer.setData("text/plain", c.dataset.cita); e.dataTransfer.effectAllowed = "move"; }
    });
    raiz.addEventListener("dragover", (e) => { const z = e.target.closest("[data-zona]"); if (z) { e.preventDefault(); z.classList.add("sobre"); } });
    raiz.addEventListener("dragleave", (e) => { const z = e.target.closest("[data-zona]"); if (z) z.classList.remove("sobre"); });
    raiz.addEventListener("drop", (e) => {
      const z = e.target.closest("[data-zona]");
      if (!z) return;
      e.preventDefault(); z.classList.remove("sobre");
      const id = e.dataTransfer.getData("text/plain");
      const datos = new FormData();
      datos.append("csrf", csrf());
      datos.append("dia", z.dataset.dia || "");
      datos.append("usuario", z.dataset.usuario || "");
      fetch("/agenda/citas/" + encodeURIComponent(id) + "/mover", { method: "POST", body: datos, headers: { "X-CSRF": csrf() } })
        .then((r) => { if (r.ok) window.location.reload(); else r.text().then(() => aviso("No se ha podido mover la cita")); })
        .catch(() => aviso("Sin conexión con el servidor"));
    });
  }

  function aviso(texto) {
    const d = document.createElement("div");
    d.className = "aviso-flotante"; d.textContent = texto;
    document.body.appendChild(d); setTimeout(() => d.remove(), 3500);
  }

  // ---- Respuestas predefinidas: insertar en el texto ----
  document.addEventListener("change", (e) => {
    const s = e.target.closest("select[data-predefinida]");
    if (!s || !s.value) return;
    const t = document.getElementById(s.dataset.predefinida);
    const opt = s.options[s.selectedIndex];
    if (t) { t.value = (t.value ? t.value + "\n\n" : "") + (opt.dataset.cuerpo || ""); t.focus(); }
    s.value = "";
  });

  // ---- Solicitar autorización: pone en copia al autorizador elegido y añade el texto de la solicitud ----
  document.addEventListener("change", (e) => {
    const s = e.target.closest("select[data-autorizacion]");
    if (!s || !s.value) return;
    const opt = s.options[s.selectedIndex];
    const t = document.getElementById(s.dataset.autorizacion);
    const copia = document.getElementById(s.dataset.copia);
    const texto = "Para esta solicitud es necesaria autorización explícita. Pongo a @" + (opt.dataset.nombre || s.value) + " en copia para agilizar dicha autorización.";
    if (t) { t.value = (t.value ? t.value + "\n\n" : "") + texto; t.focus(); }
    if (copia) {
      const ya = copia.value.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
      if (!ya.includes(s.value.toLowerCase())) copia.value = (copia.value.trim() ? copia.value.trim().replace(/,\s*$/, "") + ", " : "") + s.value;
    }
    const pub = document.querySelector("input[name=tipo][value=publico]");
    if (pub && !pub.disabled) pub.checked = true;
    s.value = "";
  });

  // ---- Asistente de IA: pasar el borrador sugerido al cuadro de respuesta (nunca se envía solo) ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-usar-borrador]");
    if (!b) return;
    const origen = document.getElementById(b.dataset.usarBorrador);
    const destino = document.getElementById("cuerpo");
    if (!origen || !destino) return;
    destino.value = origen.value;
    const publico = document.querySelector('input[name="tipo"][value="publico"]');
    if (publico && !publico.disabled) publico.checked = true;
    destino.focus();
    destino.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  // ---- Portal: datos técnicos del navegador con la solicitud (sin huellas ni identificadores) ----
  function datosNavegador() {
    const campo = document.getElementById("datos-navegador");
    if (!campo) return;
    const n = navigator;
    let zona = "";
    try { zona = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (_) { zona = ""; }
    const c = n.connection || {};
    campo.value = JSON.stringify({
      navegador: n.userAgent || "",
      plataforma: (n.userAgentData && n.userAgentData.platform) || n.platform || "",
      pantalla: screen.width + "x" + screen.height + (window.devicePixelRatio && window.devicePixelRatio !== 1 ? " @" + window.devicePixelRatio + "x" : ""),
      nucleos: n.hardwareConcurrency || "",
      memoria_gb: n.deviceMemory || "",
      idioma: n.language || "",
      zona: zona,
      conexion: c.effectiveType ? c.effectiveType + (c.downlink ? " · " + c.downlink + " Mb/s" : "") : "",
    });
  }

  // ---- Pegar imágenes (Ctrl+V) en el texto de un mensaje: se añaden a sus adjuntos ----
  function pintarPegadas(input) {
    let caja = input.form.querySelector(".pegadas");
    if (!caja) {
      caja = document.createElement("div");
      caja.className = "pegadas";
      input.insertAdjacentElement("afterend", caja);
    }
    caja.replaceChildren();
    Array.from(input.files).forEach((f, i) => {
      const item = document.createElement("span");
      item.className = "pegada";
      if (f.type.startsWith("image/")) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = URL.createObjectURL(f);
        img.onload = () => URL.revokeObjectURL(img.src);
        item.appendChild(img);
      }
      const nombre = document.createElement("span");
      nombre.textContent = f.name;
      item.appendChild(nombre);
      const quitar = document.createElement("button");
      quitar.type = "button";
      quitar.textContent = "×";
      quitar.setAttribute("aria-label", "Quitar " + f.name);
      quitar.addEventListener("click", () => {
        const dt = new DataTransfer();
        Array.from(input.files).forEach((g, j) => { if (j !== i) dt.items.add(g); });
        input.files = dt.files;
        pintarPegadas(input);
      });
      item.appendChild(quitar);
      caja.appendChild(item);
    });
  }

  document.addEventListener("paste", (e) => {
    const t = e.target.closest("textarea");
    const input = t && t.form ? t.form.querySelector('input[type="file"][name="adjuntos"]') : null;
    if (!input || !e.clipboardData) return;
    const imagenes = Array.from(e.clipboardData.files || []).filter((f) => f.type.startsWith("image/"));
    if (!imagenes.length) return;
    e.preventDefault();
    const dt = new DataTransfer();
    Array.from(input.files).forEach((f) => dt.items.add(f));
    const sello = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "");
    imagenes.forEach((f, i) => {
      const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
      dt.items.add(new File([f], "captura-" + sello + (imagenes.length > 1 ? "-" + (i + 1) : "") + "." + ext, { type: f.type }));
    });
    input.files = dt.files;
    pintarPegadas(input);
  });

  document.addEventListener("change", (e) => {
    if (e.target.matches && e.target.matches('input[type="file"][name="adjuntos"]') && e.target.form) pintarPegadas(e.target);
  });

  // ---- Control horario: pregunta de fichar al primer acceso del día («Ahora no» no vuelve a preguntar hoy) ----
  function preguntarFichaje() {
    const d = document.querySelector("dialog[data-abrir-al-cargar]");
    if (!d || typeof d.showModal !== "function") return;
    d.showModal();
    const no = d.querySelector("[data-ahora-no]");
    if (no) no.addEventListener("click", () => {
      document.cookie = "fichaje_omitido=" + d.dataset.dia + "; path=/; max-age=86400; SameSite=Lax" + (location.protocol === "https:" ? "; Secure" : "");
      d.close();
    });
  }

  // ---- Casilla «Todo» (data-todo="clase"): marca o desmarca las de esa clase y se ajusta sola ----
  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.matches && t.matches("input[data-todo]")) {
      t.form.querySelectorAll("input." + t.dataset.todo).forEach((c) => { c.checked = t.checked; });
      return;
    }
    const todo = t.form && Array.from(t.form.querySelectorAll("input[data-todo]")).find((x) => t.classList && t.classList.contains(x.dataset.todo));
    if (todo) todo.checked = Array.from(t.form.querySelectorAll("input." + todo.dataset.todo)).every((c) => c.checked);
  });

  // ---- Estado con motivo: «Esperando al cliente» y «a un tercero» piden el motivo (select[data-motivo="id"]) ----
  const ESPERAS = ["pendiente", "tercero"];
  function motivoSegun(sel) {
    const caja = document.getElementById(sel.dataset.motivo);
    if (!caja) return;
    const pide = ESPERAS.includes(sel.value);
    caja.classList.toggle("oculto", !pide);
    const campo = caja.matches("input") ? caja : caja.querySelector("input");
    if (campo) {
      campo.required = pide;
      if (pide && !campo.value && document.activeElement === sel) campo.focus();
    }
  }
  document.addEventListener("change", (e) => {
    if (e.target.matches && e.target.matches("select[data-motivo]")) motivoSegun(e.target);
  });
  function prepararMotivos(raiz) { raiz.querySelectorAll("select[data-motivo]").forEach(motivoSegun); }

  // ---- Tema claro / oscuro: se guarda en la cookie mas_tema (preferencia elegida por la persona, un año) ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tema-alternar]");
    if (!b) return;
    const raiz = document.documentElement;
    const nuevo = raiz.dataset.tema === "oscuro" ? "claro" : "oscuro";
    raiz.dataset.tema = nuevo;
    document.cookie = "mas_tema=" + nuevo + "; path=/; max-age=31536000; SameSite=Lax" + (location.protocol === "https:" ? "; Secure" : "");
  });

  // ---- Radios que muestran unos bloques y ocultan otros (data-muestra="id1 id2", data-esconde="id3") ----
  document.addEventListener("change", (e) => {
    const r = e.target;
    if (!(r.matches && r.matches("input[type=radio][data-muestra], input[type=radio][data-esconde]"))) return;
    (r.dataset.muestra || "").split(" ").filter(Boolean).forEach((id) => { const x = document.getElementById(id); if (x) x.classList.remove("oculto"); });
    (r.dataset.esconde || "").split(" ").filter(Boolean).forEach((id) => { const x = document.getElementById(id); if (x) x.classList.add("oculto"); });
  });

  // ---- Radios que muestran un bloque (data-alternar-campo="id"; con data-ocultar, lo ocultan) ----
  document.addEventListener("change", (e) => {
    const r = e.target;
    if (!(r.matches && r.matches("input[type=radio][data-alternar-campo]"))) return;
    const caja = document.getElementById(r.dataset.alternarCampo);
    if (caja) caja.classList.toggle("oculto", r.hasAttribute("data-ocultar"));
  });

  // ---- Cierre de sesión por inactividad (Administración › Ajustes › Seguridad) ----
  // <meta name="inactividad" content="segundos,aviso">. Cualquier interacción con la página cuenta (clic, teclado, ratón,
  // rueda, tocar la pantalla). La última actividad se comparte entre pestañas (localStorage) y se avisa al servidor como
  // mucho una vez por minuto, que también comprueba el tiempo (contexto._leer_sesion): así no se pierde lo que se escribe.
  function inactividad() {
    const m = document.querySelector('meta[name="inactividad"]');
    if (!m) return;
    const partes = (m.content || "").split(",").map(Number);
    const limite = partes[0] || 0, avisoSeg = partes[1] || 0;
    if (!limite) return;
    const CLAVE = "mas_actividad";
    let ultima = Date.now(), guardada = 0, latido = Date.now(), dialogo = null, saliendo = false;
    const leer = () => { let otra = 0; try { otra = Number(localStorage.getItem(CLAVE)) || 0; } catch (_) { /* sin almacenamiento */ } return Math.max(ultima, otra); };
    const marcar = () => {
      if (saliendo) return;
      ultima = Date.now();
      if (ultima - guardada > 1000) { guardada = ultima; try { localStorage.setItem(CLAVE, String(ultima)); } catch (_) { /* sin almacenamiento */ } }
      if (dialogo && dialogo.open) dialogo.close();
      if (ultima - latido > 60000) { latido = ultima; fetch("/sesion/actividad", { credentials: "same-origin", cache: "no-store" }).catch(() => {}); }
    };
    ["click", "keydown", "mousemove", "wheel", "touchstart", "scroll", "input"].forEach((ev) =>
      window.addEventListener(ev, marcar, { passive: true, capture: true }));
    const salir = () => {
      if (saliendo) return;
      saliendo = true;
      const f = document.createElement("form");
      f.method = "post"; f.action = "/salir";
      [["csrf", csrf()], ["motivo", "inactividad"]].forEach(([n, v]) => { const i = document.createElement("input"); i.type = "hidden"; i.name = n; i.value = v; f.appendChild(i); });
      document.body.appendChild(f); f.submit();
    };
    const avisar = (quedan) => {
      if (!dialogo) {
        dialogo = document.createElement("dialog");
        dialogo.className = "dialogo-inactividad";
        const cab = document.createElement("div"); cab.className = "cab";
        const h = document.createElement("h2"); h.textContent = "¿Sigues ahí?"; cab.appendChild(h);
        const cuerpo = document.createElement("div"); cuerpo.className = "cuerpo";
        const p = document.createElement("p"); p.className = "texto-inactividad"; cuerpo.appendChild(p);
        const acc = document.createElement("div"); acc.className = "acciones";
        const b2 = document.createElement("button"); b2.type = "button"; b2.className = "boton"; b2.textContent = "Cerrar sesión";
        b2.addEventListener("click", (e) => { e.stopPropagation(); salir(); });
        const b = document.createElement("button"); b.type = "button"; b.className = "boton primario"; b.textContent = "Seguir conectado";
        acc.appendChild(b2); acc.appendChild(b);
        dialogo.appendChild(cab); dialogo.appendChild(cuerpo); dialogo.appendChild(acc);
        document.body.appendChild(dialogo);
      }
      const t = quedan >= 60 ? Math.ceil(quedan / 60) + " min" : quedan + " s";
      dialogo.querySelector(".texto-inactividad").textContent = "Por seguridad, la sesión se cerrará en " + t + " si no haces nada.";
      if (!dialogo.open && typeof dialogo.showModal === "function") dialogo.showModal();
    };
    setInterval(() => {
      if (saliendo) return;
      const quieto = Math.floor((Date.now() - leer()) / 1000);
      if (quieto >= limite) salir();
      else if (avisoSeg && quieto >= limite - avisoSeg) avisar(limite - quieto);
      else if (dialogo && dialogo.open) dialogo.close();  // otra pestaña ha tenido actividad
    }, 1000);
  }

  // ---- Árboles plegables (inventario por sedes, 0.23.0): desplegar/plegar todo y buscar dentro ----
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-arbol-todo]");
    if (!b) return;
    e.preventDefault();
    e.stopPropagation();
    const raiz = document.getElementById(b.dataset.arbol);
    if (!raiz) return;
    const abrir = b.dataset.arbolTodo === "abrir";
    raiz.setAttribute("open", "");
    raiz.querySelectorAll("details.rama").forEach((d) => { if (abrir) d.setAttribute("open", ""); else d.removeAttribute("open"); });
  });
  document.addEventListener("input", (e) => {
    const i = e.target.closest("[data-arbol-buscar]");
    if (!i) return;
    const raiz = document.getElementById(i.dataset.arbolBuscar);
    if (!raiz) return;
    const t = i.value.trim().toLowerCase();
    const coincide = (el) => (el.querySelector(".linea") || el).textContent.toLowerCase().includes(t);
    raiz.querySelectorAll(".hoja").forEach((h) => h.classList.toggle("oculto-arbol", !!t && !coincide(h)));
    // De dentro afuera: una rama se ve si coincide ella o algo de dentro, y se abre para enseñarlo.
    Array.from(raiz.querySelectorAll("details.rama")).reverse().forEach((d) => {
      const propia = coincide(d.querySelector(":scope > summary"));
      const dentro = d.querySelector(":scope > .hoja:not(.oculto-arbol), :scope > details.rama:not(.oculto-arbol)");
      d.classList.toggle("oculto-arbol", !!t && !propia && !dentro);
      if (t && dentro) d.setAttribute("open", "");
      if (t && propia) d.querySelectorAll(".oculto-arbol").forEach((x) => x.classList.remove("oculto-arbol"));
    });
  });
  // Escribir en el buscador del árbol no envía el formulario de filtros (data-auto escucha «change»).
  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches("[data-arbol-buscar]")) e.preventDefault();
  });

  // ---- Mensajes de arriba: los de «hecho» y aviso se van solos (data-se-va, en segundos); los de error, con su X ----
  function mensajesTemporales(raiz) {
    raiz.querySelectorAll("[data-se-va]").forEach((m) => {
      if (m.dataset.programado) return;
      m.dataset.programado = "1";
      setTimeout(() => {
        m.classList.add("saliendo");
        setTimeout(() => m.remove(), 400);
      }, (parseInt(m.dataset.seVa, 10) || 15) * 1000);
    });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-cerrar-alerta]");
    if (b) b.closest(".alerta").remove();
  });

  document.addEventListener("DOMContentLoaded", () => { prepararTodo(document); prepararMotivos(document); tic(); datosNavegador(); preguntarFichaje(); inactividad(); mensajesTemporales(document); });
  document.addEventListener("htmx:afterSwap", (e) => prepararTodo(e.target));
})();

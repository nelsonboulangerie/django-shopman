// Quadro-negro da TV — a camada AO VIVO.
//
// ⚠️ Este arquivo existe por causa do CSP. Em produção o `script-src` não tem
// `'unsafe-inline'` (só em DEBUG), então o `<script>` inline que definia esta
// função era BLOQUEADO: o Alpine carregava, não achava `menuboard`, e cada
// expressão dele falhava — apagando de quebra o texto que o servidor tinha
// renderizado. A tela ficava com um ponto (o indicador "ao vivo", o único
// elemento sem `x-text`) e mais nada.
//
// O estado inicial vem de um `<script type="application/json">`: bloco de DADO,
// não de código, e por isso o CSP não o bloqueia.
//
// A arte (DEV-2026-249): a TV é um palco de 1920×1080 escalado para a tela. Cada
// página se arranja pelo número de seções que tem; as fotos (`image_url`, só dos
// itens que a casa escolheu) ficam em leque e um leque avança a cada 4 s. Item
// indisponível não aparece.

// Medidas do leque em px da TV: largura da polaroid, altura, altura da foto e
// quanto as de trás aparecem.
var MENUBOARD_FANS = {
  m: { pw: 272, pz: 232, pp: 168, fan: 84 },
  g: { pw: 320, pz: 288, pp: 222, fan: 78 },
  gg: { pw: 380, pz: 352, pp: 284, fan: 70 },
};
var MENUBOARD_COLS = [520, 520, 600];
var MENUBOARD_TICK = 4000;
// Página com poucos itens empilha as seções numa coluna e dá o resto às fotos.
var MENUBOARD_STACK_MAX = 9;

function menuboard() {
  var root = document.getElementById("menuboard-root");
  var inicial = JSON.parse(document.getElementById("menuboard-initial").textContent);

  var ref = root.dataset.ref;
  return {
    hydrated: false,
    board: inicial,
    live: true,
    // Rotação de páginas: o servidor pagina (board.pages) e diz a cadência
    // (board.rotate_seconds); aqui só se avança o ponteiro.
    page: 0,
    rotateTimer: null,
    rotateEvery: 0,
    fading: false,
    // Qual foto está na frente de cada leque: { chave do leque: contador }.
    front: {},
    fanTick: 0,
    k: 1,
    get art() { return this.board.art || { lead: [], seal: "", seal_icon: "", footer: "", texture: "" }; },
    get tex() { return this.art.texture === "paint"; },
    get sleeping() { return this.board.is_active !== false && this.board.is_sleeping === true; },
    get showing() { return this.board.is_active !== false && this.board.is_sleeping !== true; },
    get sleepMessages() { return this.board.sleep_messages || []; },
    get pages() {
      var pages = this.board.pages || [];
      return pages.length ? pages : [{ groups: this.board.groups || [] }];
    },
    get currentGroups() {
      var pages = this.pages;
      return (pages[this.page] || pages[0]).groups || [];
    },
    // Seções da página com o que se vende agora (indisponível não aparece).
    visibleGroups: function (groups) {
      var out = [];
      (groups || []).forEach(function (g) {
        var items = (g.items || []).filter(function (it) { return it.available; });
        if (items.length) {
          out.push({ title: g.title, ref: g.ref || g.title, subtitle: g.subtitle || [], icon: g.icon || "", items: items });
        }
      });
      return out;
    },
    get nextName() {
      var next = this.pages[(this.page + 1) % this.pages.length] || {};
      var names = this.visibleGroups(next.groups).map(function (g) { return g.title; });
      if (names.length < 2) { return names.join(""); }
      return names.slice(0, -1).join(", ") + " e " + names[names.length - 1];
    },
    get totalItems() { return (this.board.groups || []).reduce(function (n, g) { return n + (g.items || []).length; }, 0); },
    brl: function (q) { return "R$ " + ((q || 0) / 100).toFixed(2).replace(".", ","); },
    // Bloco de leque para uma seção: as até três fotos dela.
    fan: function (g, size, align, colWidth, where) {
      var photos = g.items.filter(function (it) { return it.image_url; }).slice(0, 3);
      if (!photos.length) { return null; }
      var s = MENUBOARD_FANS[size];
      var left = align === "r" ? colWidth - s.pw - s.fan - 14 : align === "l" ? s.fan + 14 : Math.round((colWidth - s.pw) / 2);
      var tilt = { r: -2, c: 1.5, l: -1.5 }[align];
      return {
        type: "fan", key: "fan-" + this.page + "-" + g.ref, where: where || "", photos: photos,
        zoneStyle: "--pw:" + s.pw + "px;--pz:" + s.pz + "px;--pp:" + s.pp + "px",
        slotStyle: "left:" + left + "px;--r:" + tilt + "deg;--fan:" + s.fan + "px",
      };
    },
    group: function (g) {
      return { type: "group", key: "g-" + this.page + "-" + g.ref, title: g.title, subtitle: g.subtitle, icon: g.icon, items: g.items };
    },
    // O arranjo da página, pelo número de seções:
    //   3 seções → uma por coluna, fotos embaixo, no alto e embaixo (direita, centro, esquerda);
    //   2 seções → listas nas pontas e as fotos no meio; com poucos itens, as duas
    //              listas empilhadas e as fotos grandes nas outras colunas;
    //   1 seção  → lista e fotos grandes ao lado;
    //   4 ou mais → só as listas, em três colunas.
    get layout() {
      var self = this;
      var gs = this.visibleGroups(this.currentGroups);
      var cols = [];
      var kind = "cols";
      var compact = function (b) { return b.filter(Boolean); };
      if (gs.length === 3) {
        var where = ["bottom", "top", "bottom"], align = ["r", "c", "l"];
        gs.forEach(function (g, i) {
          var f = self.fan(g, "m", align[i], MENUBOARD_COLS[i], where[i]);
          var blocks = where[i] === "top" ? [f, self.group(g)] : [self.group(g), f];
          cols.push({ key: "c" + i, cls: "", blocks: compact(blocks) });
        });
      } else if (gs.length === 2) {
        var total = gs[0].items.length + gs[1].items.length;
        if (total <= MENUBOARD_STACK_MAX) {
          cols.push({ key: "c0", cls: "stack", blocks: [self.group(gs[0]), self.group(gs[1])] });
          var f0 = self.fan(gs[0], "gg", "c", MENUBOARD_COLS[1]);
          var f1 = self.fan(gs[1], "gg", "c", MENUBOARD_COLS[2]);
          cols.push({ key: "c1", cls: "photos up", blocks: compact([f0]) });
          cols.push({ key: "c2", cls: "photos dn", blocks: compact([f1]) });
        } else {
          cols.push({ key: "c0", cls: "", blocks: [self.group(gs[0])] });
          cols.push({ key: "c1", cls: "photos", blocks: compact([self.fan(gs[0], "g", "c", MENUBOARD_COLS[1]), self.fan(gs[1], "g", "c", MENUBOARD_COLS[1])]) });
          cols.push({ key: "c2", cls: "", blocks: [self.group(gs[1])] });
        }
      } else if (gs.length === 1) {
        cols.push({ key: "c0", cls: "", blocks: [self.group(gs[0])] });
        cols.push({ key: "c1", cls: "photos", blocks: compact([self.fan(gs[0], "gg", "c", MENUBOARD_COLS[1])]) });
      } else if (gs.length > 3) {
        kind = "plain";
        cols.push({ key: "c0", cls: "", blocks: gs.map(function (g) { return self.group(g); }) });
      }
      return { kind: kind, cols: cols };
    },
    // Posição de cada foto no leque: 0 na frente, 1 atrás à esquerda, 2 atrás à
    // direita. A cada avanço a de trás vem para a frente e a da frente vai para trás.
    pos: function (b, j) {
      var n = b.photos.length;
      var f = this.front[b.key] || 0;
      return (((j - f) % n) + n) % n;
    },
    advanceFan: function () {
      var fans = [];
      this.layout.cols.forEach(function (c) {
        c.blocks.forEach(function (b) { if (b.type === "fan" && b.photos.length > 1) { fans.push(b.key); } });
      });
      if (!fans.length) { return; }
      var key = fans[this.fanTick++ % fans.length];
      this.front[key] = (this.front[key] || 0) + 1;
    },
    // Escala o palco de 1920×1080 para a tela, sem distorcer.
    fit: function () {
      var stage = this.$refs.stage;
      if (!stage) { return; }
      var s = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
      stage.style.transform = "translate(" + (window.innerWidth - 1920 * s) / 2 + "px," + (window.innerHeight - 1080 * s) / 2 + "px) scale(" + s + ")";
    },
    // Depois de desenhar: o espaço que sobra numa coluna vai metade para entre os
    // itens (meio-termo pedido pelo dono), com teto; e se alguma coluna não couber,
    // a letra encolhe um pouco até caber (nunca abaixo de 80%).
    settle: function () {
      var self = this;
      this.$nextTick(function () {
        var spread = function () {
          root.querySelectorAll(".tv.board .list").forEach(function (l) {
            if (l.closest(".stack")) { return; }
            var its = Array.prototype.slice.call(l.children).filter(function (e) { return e.classList.contains("it"); });
            if (its.length < 2) { return; }
            l.style.setProperty("--gap", "0px");
            var used = its.reduce(function (a, e) { return a + e.offsetHeight; }, 0);
            var even = Math.max(0, (l.clientHeight - used) / (its.length - 1));
            l.style.setProperty("--gap", Math.min(40, Math.round((15 + even) / 2)) + "px");
          });
        };
        var overflows = function () {
          return Array.prototype.some.call(root.querySelectorAll(".tv.board .sec"), function (s) { return s.scrollHeight > s.clientHeight + 1; });
        };
        // Cada medida começa do zero e escreve a escala direto no DOM: o valor
        // reativo só acompanha no fim, para que duas medidas seguidas (fonte
        // chegando, refresh) não se atropelem.
        var board = root.querySelector(".tv.board");
        if (!board) { return; }
        var k = 1;
        board.style.setProperty("--k", k);
        spread();
        var guard = 0;
        while (overflows() && k > 0.8 && guard++ < 6) {
          k = Math.round((k - 0.04) * 100) / 100;
          board.style.setProperty("--k", k);
          spread();
        }
        self.k = k;
      });
    },
    syncRotation: function () {
      // O refresh troca `board` inteiro: o ponteiro precisa de clamp (o nº
      // de páginas pode ter mudado) e o timer segue `rotate_seconds` — que
      // também pode ter mudado, então ele é refeito quando a cadência muda.
      var self = this;
      if (this.page >= this.pages.length) { this.page = 0; }
      var every = this.pages.length > 1 ? (this.board.rotate_seconds || 0) : 0;
      if (every === this.rotateEvery) { return; }
      this.rotateEvery = every;
      if (this.rotateTimer) { clearInterval(this.rotateTimer); this.rotateTimer = null; }
      if (every > 0) {
        this.rotateTimer = setInterval(function () {
          // Troca suave: a página some, a próxima entra.
          self.fading = true;
          setTimeout(function () {
            self.page = (self.page + 1) % self.pages.length;
            self.fading = false;
            self.settle();
          }, 700);
        }, every * 1000);
      }
    },
    refresh: function () {
      var self = this;
      fetch("/menuboard/" + ref + "/data/", { headers: { accept: "application/json" }, credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (b) { if (b) { self.board = b; self.live = true; self.syncRotation(); self.settle(); } })
        .catch(function () { self.live = false; });
    },
    init: function () {
      var self = this;
      // A partir daqui quem desenha é o Alpine: o bloco do servidor sai de
      // cena e o dele entra. Sem esta linha os dois apareceriam juntos.
      this.hydrated = true;
      this.syncRotation();
      // Quem esconde a pintura do servidor é o Alpine, de dentro do init:
      // se ele não rodar, ela fica. É a diferença entre falhar aberto e
      // falhar fechado, e foi o que deixou a TV em branco.
      var servidor = document.getElementById("menuboard-server");
      if (servidor) { servidor.remove(); }
      this.fit();
      window.addEventListener("resize", function () { self.fit(); });
      this.settle();
      // A letra pintada chega depois do primeiro desenho (e só é pedida quando o
      // Alpine põe o texto na tela): cada fonte que termina de chegar remede.
      if (document.fonts) {
        document.fonts.ready.then(function () { self.settle(); });
        document.fonts.addEventListener("loadingdone", function () { self.settle(); });
      }
      setInterval(function () { self.advanceFan(); }, MENUBOARD_TICK);
      try {
        var es = new EventSource("/menuboard/" + ref + "/events/");
        var onEvt = function () { self.refresh(); };
        es.onmessage = onEvt;
        ["listing-changed", "product-paused", "stock-update"].forEach(function (t) { es.addEventListener(t, onEvt); });
        es.onopen = function () { self.live = true; };
        es.onerror = function () { self.live = false; };
      } catch (e) { self.live = false; }
      setInterval(function () { self.refresh(); }, 30000);
    },
  };
}

(function () {
  "use strict";

  var dataEl = document.getElementById("lindy-data");
  if (!dataEl) return;
  var DATA;
  try {
    DATA = JSON.parse(dataEl.textContent);
  } catch (e) {
    return;
  }

  var toastEl = document.getElementById("toast");
  var toastTimer = null;
  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add("is-show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toastEl.classList.remove("is-show");
    }, 2200);
  }

  // Theme toggle (persists preference, follows OS by default)
  var themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      var next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try {
        localStorage.setItem("lindy-theme", next);
      } catch (e) {}
      showToast(next === "dark" ? DATA.ui.themeDark : DATA.ui.themeLight);
    });
  }

  // Mobile nav drawer
  var menuBtn = document.getElementById("menu-toggle");
  var siteNav = document.getElementById("site-nav");
  if (menuBtn && siteNav) {
    menuBtn.addEventListener("click", function () {
      var open = siteNav.classList.toggle("is-open");
      menuBtn.setAttribute("aria-expanded", String(open));
    });
    siteNav.querySelectorAll("a").forEach(function (a) {
      a.addEventListener("click", function () {
        siteNav.classList.remove("is-open");
        menuBtn.setAttribute("aria-expanded", "false");
      });
    });
  }

  // Language switcher: remember choice and preserve active section hash / scroll ratio
  document.querySelectorAll("a[data-lang-target]").forEach(function (link) {
    link.addEventListener("click", function (ev) {
      var targetLang = link.getAttribute("data-lang-target");
      try {
        localStorage.setItem("lindy-lang", targetLang);
        sessionStorage.setItem(
          "lindy-scroll-ratio",
          String(window.scrollY / Math.max(1, document.body.scrollHeight - window.innerHeight))
        );
      } catch (e) {}
      if (window.location.hash) {
        ev.preventDefault();
        window.location.href = link.getAttribute("href") + window.location.hash;
      }
    });
  });

  // Restore language-switch scroll position gently if returning via switcher
  try {
    var savedRatio = sessionStorage.getItem("lindy-scroll-ratio");
    if (savedRatio && !window.location.hash) {
      sessionStorage.removeItem("lindy-scroll-ratio");
      var r = parseFloat(savedRatio);
      if (r > 0.02 && r <= 1) {
        requestAnimationFrame(function () {
          window.scrollTo({
            top: Math.round(r * (document.body.scrollHeight - window.innerHeight)),
            behavior: "auto"
          });
        });
      }
    }
  } catch (e) {}

  // Scrollspy active nav highlight
  var sections = Array.from(document.querySelectorAll("main section[id]"));
  var navLinks = Array.from(document.querySelectorAll('.nav-links a[href^="#"]'));
  if ("IntersectionObserver" in window && sections.length && navLinks.length) {
    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            var id = "#" + entry.target.id;
            navLinks.forEach(function (a) {
              a.classList.toggle("is-current", a.getAttribute("href") === id);
            });
          }
        });
      },
      { rootMargin: "-35% 0px -55% 0px", threshold: 0.01 }
    );
    sections.forEach(function (s) { observer.observe(s); });
  }

  // Interactive Case Explorer (3 domains × 3 conditions)
  var cases = DATA.cases.items;
  var caseUI = DATA.cases.ui;
  var activeCaseIdx = 0;
  var activeOptIdx = cases[0].default_option || 1;

  var elHistSummary = document.getElementById("case-history-summary");
  var elQuestion = document.getElementById("case-question");
  var elConds = document.getElementById("case-conditions");
  var elNotes = document.getElementById("case-notes");
  var elVerdictCard = document.getElementById("case-verdict-card");
  var elVerdictTag = document.getElementById("case-verdict-tag");
  var elHeadline = document.getElementById("case-headline");
  var elAnalysis = document.getElementById("case-analysis");
  var elDiffs = document.getElementById("case-diffs");
  var elAction = document.getElementById("case-action");
  var elOpenQ = document.getElementById("case-open-q");
  var elComicDrawer = document.getElementById("case-comic-drawer");

  function clearEl(el) {
    while (el && el.firstChild) el.removeChild(el.firstChild);
  }

  function renderCase(animate) {
    var c = cases[activeCaseIdx];
    var opt = c.options[activeOptIdx] || c.options[0];
    if (!elVerdictCard) return;

    if (animate) {
      elVerdictCard.classList.add("is-updating");
    }

    var applyUpdate = function () {
      document.querySelectorAll(".domain-tab").forEach(function (btn, idx) {
        var isSel = idx === activeCaseIdx;
        btn.classList.toggle("is-active", isSel);
        btn.setAttribute("aria-selected", String(isSel));
      });

      if (elHistSummary) elHistSummary.textContent = c.history_summary;
      if (elQuestion) elQuestion.textContent = c.question;

      // Render condition toggle buttons
      clearEl(elConds);
      c.options.forEach(function (o, i) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "cond-btn";
        btn.setAttribute("aria-pressed", String(i === activeOptIdx));
        btn.textContent = o.label;
        btn.addEventListener("click", function () {
          if (activeOptIdx === i) return;
          activeOptIdx = i;
          renderCase(true);
        });
        elConds.appendChild(btn);
      });

      // Render evidence note cards
      clearEl(elNotes);
      opt.notes.forEach(function (n) {
        var art = document.createElement("article");
        art.className = "mini-note" + (n.highlight ? " is-highlighted" : "");
        var top = document.createElement("div");
        top.className = "mini-note-top";
        var kind = document.createElement("span");
        kind.className = "mini-note-kind";
        kind.textContent = n.kind;
        var ref = document.createElement("span");
        ref.className = "mini-note-ref";
        ref.textContent = n.ref;
        top.appendChild(kind);
        top.appendChild(ref);
        var p = document.createElement("p");
        p.textContent = n.excerpt;
        art.appendChild(top);
        art.appendChild(p);
        elNotes.appendChild(art);
      });

      // Verdict card
      elVerdictTag.className = "verdict-pill status-" + opt.tone;
      elVerdictTag.textContent = opt.verdict_tag;
      elHeadline.textContent = opt.headline;
      elAnalysis.textContent = opt.analysis;

      // Diff chips
      clearEl(elDiffs);
      opt.diffs.forEach(function (d) {
        var chip = document.createElement("div");
        chip.className = "diff-chip diff-" + d.state;
        var lbl = document.createElement("span");
        lbl.className = "diff-label";
        lbl.textContent = d.label;
        var val = document.createElement("span");
        val.className = "diff-value";
        val.textContent = d.value;
        chip.appendChild(lbl);
        chip.appendChild(val);
        elDiffs.appendChild(chip);
      });

      elAction.textContent = opt.action;
      elOpenQ.textContent = opt.open_question;

      if (elComicDrawer) {
        elComicDrawer.style.display = c.has_comic ? "" : "none";
      }

      elVerdictCard.classList.remove("is-updating");
    };

    if (animate) {
      setTimeout(applyUpdate, 90);
    } else {
      applyUpdate();
    }
  }

  document.querySelectorAll(".domain-tab").forEach(function (btn, idx) {
    btn.addEventListener("click", function () {
      if (activeCaseIdx === idx) return;
      activeCaseIdx = idx;
      activeOptIdx = cases[idx].default_option || 0;
      renderCase(true);
    });
  });

  // Bind initial condition buttons (pre-rendered for no-JS)
  if (elConds) {
    elConds.querySelectorAll(".cond-btn").forEach(function (btn, idx) {
      btn.addEventListener("click", function () {
        activeOptIdx = idx;
        renderCase(true);
      });
    });
  }

  // Interactive Cross-AI Handoff Demo
  var hSave = document.getElementById("handoff-save");
  var hSwitch = document.getElementById("handoff-switch");
  var hReset = document.getElementById("handoff-reset");
  var laneA = document.getElementById("lane-a");
  var laneStore = document.getElementById("lane-store");
  var laneB = document.getElementById("lane-b");
  var storeBody = document.getElementById("lane-store-body");
  var laneABody = document.getElementById("lane-a-body");
  var laneBBody = document.getElementById("lane-b-body");
  var H = DATA.handoff;

  function renderSavedStore() {
    clearEl(storeBody);
    var wrap = document.createElement("div");
    wrap.className = "store-card";
    H.store.saved_fields.forEach(function (f) {
      var box = document.createElement("div");
      box.className = "kv";
      var k = document.createElement("strong");
      k.textContent = f.k;
      var v = document.createElement("span");
      v.textContent = f.v;
      box.appendChild(k);
      box.appendChild(v);
      wrap.appendChild(box);
    });
    storeBody.appendChild(wrap);
  }

  if (hSave && hSwitch && hReset) {
    hSave.addEventListener("click", function () {
      laneA.classList.remove("is-active");
      laneStore.classList.add("is-saved");
      laneABody.textContent = H.agent_a.saved_text;
      renderSavedStore();
      hSave.disabled = true;
      hSwitch.disabled = false;
      hSwitch.focus();
      showToast(H.toast_saved);
    });

    hSwitch.addEventListener("click", function () {
      laneB.classList.add("is-active");
      laneBBody.textContent = H.agent_b.resumed_text;
      hSwitch.disabled = true;
      showToast(H.toast_resumed);
    });

    hReset.addEventListener("click", function () {
      laneA.classList.add("is-active");
      laneStore.classList.remove("is-saved");
      laneB.classList.remove("is-active");
      laneABody.textContent = H.agent_a.text;
      storeBody.textContent = H.store.empty;
      laneBBody.textContent = H.agent_b.waiting;
      hSave.disabled = false;
      hSwitch.disabled = true;
    });
  }

  // Quick Start tabs + OS toggle
  var activeOS = /win/i.test(navigator.platform || navigator.userAgent) ? "win" : "unix";
  var cmdDemo = document.getElementById("cmd-demo");
  var cmdInstall = document.getElementById("cmd-install");

  function syncOS() {
    document.querySelectorAll(".os-btn").forEach(function (btn) {
      var isAct = btn.getAttribute("data-os") === activeOS;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-pressed", String(isAct));
    });
    if (cmdDemo) cmdDemo.textContent = DATA.quickstart.commands.demo[activeOS];
    if (cmdInstall) cmdInstall.textContent = DATA.quickstart.commands.install[activeOS];
  }
  syncOS();

  document.querySelectorAll(".os-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeOS = btn.getAttribute("data-os") === "unix" ? "unix" : "win";
      syncOS();
    });
  });

  document.querySelectorAll(".mode-tab").forEach(function (tab) {
    tab.addEventListener("click", function () {
      var mode = tab.getAttribute("data-mode");
      document.querySelectorAll(".mode-tab").forEach(function (t) {
        var sel = t === tab;
        t.classList.toggle("is-active", sel);
        t.setAttribute("aria-selected", String(sel));
      });
      document.querySelectorAll(".start-pane").forEach(function (pane) {
        pane.classList.toggle("is-active", pane.getAttribute("data-pane") === mode);
      });
    });
  });

  // One-click Copy buttons
  document.querySelectorAll(".copy-btn").forEach(function (btn) {
    var origText = btn.textContent;
    btn.addEventListener("click", function () {
      var target = document.getElementById(btn.getAttribute("data-copy-target"));
      if (!target) return;
      var text = target.textContent.trim();
      var onDone = function () {
        btn.textContent = DATA.ui.copied;
        showToast(DATA.ui.copiedToast);
        setTimeout(function () { btn.textContent = origText; }, 1800);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(onDone).catch(function () {
          fallbackCopy(text, onDone);
        });
      } else {
        fallbackCopy(text, onDone);
      }
    });
  });

  function fallbackCopy(text, cb) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      cb();
    } catch (e) {
      showToast(DATA.ui.copyFail);
    }
  }
})();

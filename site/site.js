// Landing-page enhancements: copy buttons and a subtle scroll reveal.
(function () {
  "use strict";

  // Copy-to-clipboard buttons on the install and citation code blocks.
  var buttons = document.querySelectorAll("[data-copy]");
  Array.prototype.forEach.call(buttons, function (btn) {
    var block = btn.closest(".codeblock");
    var pre = block && block.querySelector("pre");
    if (!pre) return;
    btn.hidden = false;
    var label = btn.textContent;
    var timer = null;
    btn.addEventListener("click", function () {
      var text = pre.textContent.replace(/\n$/, "");
      var done = function (ok) {
        btn.textContent = ok ? "Copied" : "Press Ctrl+C";
        btn.setAttribute("data-state", ok ? "copied" : "failed");
        window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          btn.textContent = label;
          btn.removeAttribute("data-state");
        }, 1800);
      };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, function () { fallback(text, done); });
      } else {
        fallback(text, done);
      }
    });
  });

  function fallback(text, done) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(area);
    done(ok);
  }

  // Subtle fade-in on scroll. Skipped when the visitor prefers reduced motion.
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce || !("IntersectionObserver" in window)) return;
  var targets = document.querySelectorAll(
    ".intro-grid > *, .block-head, .cards > *, .commands > *, .install > h3, .steps, .diagram, .doc-list, .gallery, .citation"
  );
  var observer = new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    });
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
  Array.prototype.forEach.call(targets, function (el) {
    // Elements already on screen at load are shown without waiting.
    if (el.getBoundingClientRect().top < window.innerHeight * 0.92) {
      el.classList.add("reveal", "is-visible");
    } else {
      el.classList.add("reveal");
      observer.observe(el);
    }
  });
})();

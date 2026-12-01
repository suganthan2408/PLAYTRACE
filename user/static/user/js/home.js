(() => {
  const carousel = document.querySelector("[data-pt-home-carousel]");
  if (!carousel) return;

  const slides = Array.from(carousel.querySelectorAll("[data-pt-home-slide]"));
  if (slides.length < 2) return;

  const dots = Array.from(carousel.querySelectorAll("[data-pt-home-to]"));
  const progress = carousel.querySelector("[data-pt-home-progress]");
  const pauseButton = carousel.querySelector("[data-pt-home-pause]");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let activeIndex = Math.max(
    0,
    slides.findIndex((slide) => slide.classList.contains("is-active")),
  );
  let paused = reducedMotion.matches;
  let hovered = false;
  let focused = false;
  let timer;

  const restartProgress = () => {
    if (!progress) return;
    progress.classList.remove("is-running");
    progress.style.animation = "none";
    void progress.offsetWidth;
    progress.style.animation = "";
    if (!paused && !hovered && !focused && !document.hidden && !reducedMotion.matches) {
      progress.classList.add("is-running");
    }
  };

  const showSlide = (index) => {
    activeIndex = (index + slides.length) % slides.length;
    slides.forEach((slide, slideIndex) => {
      const active = slideIndex === activeIndex;
      slide.classList.toggle("is-active", active);
      slide.setAttribute("aria-hidden", String(!active));
    });
    dots.forEach((dot, dotIndex) => {
      const active = dotIndex === activeIndex;
      dot.classList.toggle("is-active", active);
      dot.setAttribute("aria-current", String(active));
    });
    restartProgress();
  };

  const setPaused = (value) => {
    paused = value;
    if (pauseButton) {
      pauseButton.setAttribute("aria-label", paused ? "Play slideshow" : "Pause slideshow");
      pauseButton.setAttribute("aria-pressed", String(paused));
      pauseButton.textContent = paused ? "▶" : "Ⅱ";
    }
    restartProgress();
  };

  carousel.querySelector("[data-pt-home-previous]")?.addEventListener("click", () => {
    showSlide(activeIndex - 1);
  });
  carousel.querySelector("[data-pt-home-next]")?.addEventListener("click", () => {
    showSlide(activeIndex + 1);
  });
  dots.forEach((dot) => {
    dot.addEventListener("click", () => showSlide(Number(dot.dataset.ptHomeTo)));
  });
  pauseButton?.addEventListener("click", () => setPaused(!paused));

  carousel.addEventListener("mouseenter", () => {
    hovered = true;
    restartProgress();
  });
  carousel.addEventListener("mouseleave", () => {
    hovered = false;
    restartProgress();
  });
  carousel.addEventListener("focusin", () => {
    focused = true;
    restartProgress();
  });
  carousel.addEventListener("focusout", (event) => {
    if (!carousel.contains(event.relatedTarget)) {
      focused = false;
      restartProgress();
    }
  });

  const startTimer = () => {
    window.clearInterval(timer);
    timer = window.setInterval(() => {
      if (!paused && !hovered && !focused && !document.hidden && !reducedMotion.matches) {
        showSlide(activeIndex + 1);
      }
    }, 5000);
  };

  document.addEventListener("visibilitychange", restartProgress);
  reducedMotion.addEventListener("change", (event) => {
    if (event.matches) setPaused(true);
    else restartProgress();
  });

  setPaused(paused);
  showSlide(activeIndex);
  startTimer();
})();
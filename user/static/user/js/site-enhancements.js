(() => {
  const themeButton = document.querySelector("[data-theme-toggle]");
  const themeKey = "playtrace-theme";
  const isStorageUnavailable = (error) =>
    error instanceof DOMException &&
    (error.name === "SecurityError" || error.name === "QuotaExceededError");
  const setTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    if (themeButton) {
      const isLight = theme === "light";
      themeButton.setAttribute("aria-pressed", String(isLight));
      themeButton.setAttribute(
        "aria-label",
        `Switch to ${isLight ? "dark" : "light"} mode`,
      );
      const icon = themeButton.querySelector("[data-theme-icon]");
      const label = themeButton.querySelector("[data-theme-label]");
      if (icon) icon.textContent = isLight ? "☀" : "☾";
      if (label) label.textContent = isLight ? "Dark mode" : "Light mode";
    }
  };

  try {
    const savedTheme = window.localStorage.getItem(themeKey);
    setTheme(savedTheme === "light" || savedTheme === "dark" ? savedTheme : "dark");
  } catch (error) {
    if (!isStorageUnavailable(error)) throw error;
    setTheme(document.documentElement.dataset.theme || "dark");
  }

  themeButton?.addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    setTheme(theme);
    try {
      window.localStorage.setItem(themeKey, theme);
    } catch (error) {
      if (!isStorageUnavailable(error)) throw error;
      // The selected theme remains active for the current page when storage is unavailable.
    }
  });

  document.querySelectorAll("[data-slideshow]").forEach((slideshow) => {
    const slides = Array.from(slideshow.querySelectorAll("[data-slide]"));
    if (slides.length < 2) return;

    const indicators = Array.from(slideshow.querySelectorAll("[data-slide-to]"));
    const pauseButton = slideshow.querySelector("[data-slide-pause]");
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let activeIndex = Math.max(
      0,
      slides.findIndex((slide) => slide.classList.contains("is-active")),
    );
    let paused = reduceMotion.matches;
    let hovered = false;
    let focused = false;

    const showSlide = (index) => {
      activeIndex = (index + slides.length) % slides.length;
      slides.forEach((slide, slideIndex) => {
        const isActive = slideIndex === activeIndex;
        slide.classList.toggle("is-active", isActive);
        slide.setAttribute("aria-hidden", String(!isActive));
      });
      indicators.forEach((indicator, indicatorIndex) => {
        const isActive = indicatorIndex === activeIndex;
        indicator.classList.toggle("is-active", isActive);
        indicator.setAttribute("aria-current", String(isActive));
      });
    };

    const setPaused = (shouldPause) => {
      paused = shouldPause;
      if (pauseButton) {
        pauseButton.setAttribute("aria-label", paused ? "Play slideshow" : "Pause slideshow");
        pauseButton.textContent = paused ? "▶" : "Ⅱ";
      }
    };

    setPaused(paused);
    slideshow.querySelector("[data-slide-previous]")?.addEventListener("click", () => {
      showSlide(activeIndex - 1);
    });
    slideshow.querySelector("[data-slide-next]")?.addEventListener("click", () => {
      showSlide(activeIndex + 1);
    });
    indicators.forEach((indicator) => {
      indicator.addEventListener("click", () => {
        showSlide(Number(indicator.dataset.slideTo));
      });
    });
    pauseButton?.addEventListener("click", () => setPaused(!paused));
    slideshow.addEventListener("mouseenter", () => { hovered = true; });
    slideshow.addEventListener("mouseleave", () => { hovered = false; });
    slideshow.addEventListener("focusin", () => { focused = true; });
    slideshow.addEventListener("focusout", (event) => {
      if (!slideshow.contains(event.relatedTarget)) focused = false;
    });
    reduceMotion.addEventListener("change", (event) => {
      if (event.matches) setPaused(true);
    });

    window.setInterval(() => {
      if (!paused && !hovered && !focused && !document.hidden) showSlide(activeIndex + 1);
    }, 6500);
  });
})();

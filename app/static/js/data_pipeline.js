(function () {
  function getElement(id) {
    return document.getElementById(id);
  }

  function setText(id, value) {
    const element = getElement(id);
    if (element) {
      element.textContent = value;
    }
  }

  function setProgress(value) {
    const progress = Math.max(0, Math.min(100, Number(value) || 0));
    const fill = getElement("progress-fill");
    if (fill) {
      fill.style.width = `${progress}%`;
    }
    setText("progress-value", `${progress}%`);
  }

  function updateSourceCards(sources) {
    sources.forEach((source) => {
      const card = document.querySelector(`[data-source-id="${source.id}"]`);
      if (!card) {
        return;
      }
      card.classList.remove("is-waiting", "is-running", "is-ready");
      card.classList.add(`is-${source.status}`);

      const status = card.querySelector(".source-status");
      if (status) {
        status.className = `source-status status-${source.status}`;
        status.textContent = source.status_label;
      }
    });
  }

  function buildManifestPreview(manifest) {
    if (!manifest) {
      return "{}";
    }

    const compactManifest = {
      run_id: manifest.run_id,
      region: manifest.region,
      period: manifest.period,
      polygon: manifest.polygon,
      grid: manifest.grid,
      stage: manifest.stage,
      progress: manifest.progress,
      prepared_layers: manifest.prepared_sources,
      artifacts: manifest.artifacts,
    };
    return JSON.stringify(compactManifest, null, 2);
  }

  function updateLog(logs) {
    const log = getElement("run-log");
    if (!log) {
      return;
    }
    log.innerHTML = "";
    if (!logs || logs.length === 0) {
      const item = document.createElement("li");
      item.textContent = "Контур подготовлен к запуску.";
      log.appendChild(item);
      return;
    }

    logs.forEach((entry) => {
      const item = document.createElement("li");
      item.innerHTML = `<span>${entry.time}</span>${entry.message}`;
      log.appendChild(item);
    });
  }

  function updatePipeline(payload) {
    if (!payload) {
      return;
    }

    setText("run-id", payload.id);
    setText("run-status", payload.status === "completed" ? "готово" : "в работе");
    setText("stage-title", payload.stage ? payload.stage.title : "Подготовка слоёв");
    setText("prepared-sources", payload.prepared_sources || 0);
    setProgress(payload.progress || 0);
    updateSourceCards(payload.sources || []);
    updateLog(payload.logs || []);

    const manifest = getElement("manifest-preview");
    if (manifest) {
      manifest.textContent = buildManifestPreview(payload.manifest);
    }

    const runPanel = getElement("pipeline-run");
    if (runPanel) {
      runPanel.classList.toggle("is-completed", payload.status === "completed");
    }

    const nextAction = getElement("pipeline-next-action");
    if (nextAction) {
      nextAction.classList.toggle("is-hidden", payload.status !== "completed");
    }
  }

  async function fetchRun(runId) {
    const response = await fetch(`/api/data-collection/${runId}`);
    if (!response.ok) {
      throw new Error("Не удалось получить состояние контура");
    }
    return response.json();
  }

  function pollRun(runId) {
    window.clearInterval(window.agroPipelineTimer);
    window.agroPipelineTimer = window.setInterval(async () => {
      try {
        const payload = await fetchRun(runId);
        updatePipeline(payload);
        if (payload.status === "completed") {
          window.clearInterval(window.agroPipelineTimer);
        }
      } catch (error) {
        window.clearInterval(window.agroPipelineTimer);
        setText("run-status", "ошибка");
      }
    }, 500);
  }

  async function startPipeline(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const button = getElement("pipeline-start");
    const formData = new FormData(form);
    const payload = Object.fromEntries(formData.entries());

    if (button) {
      button.disabled = true;
      button.textContent = "Подготовка слоёв запущена";
    }

    try {
      const response = await fetch("/api/data-collection/start", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        throw new Error("Не удалось запустить контур");
      }
      const run = await response.json();
      updatePipeline(run);
      pollRun(run.id);
    } catch (error) {
      setText("run-status", "ошибка запуска");
    } finally {
      window.setTimeout(() => {
        if (button) {
          button.disabled = false;
          button.textContent = "Запустить подготовку слоёв";
        }
      }, 900);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const form = getElement("pipeline-form");
    if (form) {
      form.addEventListener("submit", startPipeline);
    }

    if (window.AGRO_PIPELINE_INITIAL) {
      updatePipeline(window.AGRO_PIPELINE_INITIAL);
      if (window.AGRO_PIPELINE_INITIAL.status !== "completed") {
        pollRun(window.AGRO_PIPELINE_INITIAL.id);
      }
    }
  });
})();

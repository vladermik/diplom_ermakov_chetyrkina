(function () {
  const runCard = document.getElementById("model-run");
  if (!runCard) {
    return;
  }

  const calculationId = runCard.dataset.calculationId;
  const startButton = document.getElementById("model-start");
  const resultLink = document.getElementById("model-result-link");
  const context = window.AGRO_MODEL_CONTEXT || {};
  const workflowSteps = {
    territory: document.querySelector('[data-workflow-step="territory"]'),
    layers: document.querySelector('[data-workflow-step="layers"]'),
    model: document.querySelector('[data-workflow-step="model"]'),
  };

  function setText(id, value) {
    const element = document.getElementById(id);
    if (element) {
      element.textContent = value;
    }
  }

  function setProgress(value) {
    const progress = Math.max(0, Math.min(100, Number(value) || 0));
    const fill = document.getElementById("model-progress-fill");
    if (fill) {
      fill.style.width = `${progress}%`;
    }
    setText("model-progress-value", `${progress}%`);
  }

  function setStepState(step, state) {
    if (!step) {
      return;
    }
    step.classList.remove("is-done", "is-current", "is-locked", "is-running");
    step.classList.add(`is-${state}`);
  }

  function setLayersReady(value) {
    context.layersReady = Boolean(value);
    runCard.dataset.layersReady = context.layersReady ? "true" : "false";
    runCard.classList.toggle("is-blocked", !context.layersReady);
    if (startButton) {
      startButton.disabled = false;
      if (!context.layersReady) {
        startButton.textContent = "Перейти к подготовке слоев";
        startButton.dataset.action = "contour";
      }
    }
  }

  function syncWorkflow(payload) {
    const layersReady = Boolean(context.layersReady);
    const isRunning = payload && payload.status !== "completed";
    const isCompleted = payload && payload.status === "completed";

    setStepState(workflowSteps.territory, "done");
    setStepState(workflowSteps.layers, layersReady ? "done" : "current");

    if (!layersReady) {
      setStepState(workflowSteps.model, "locked");
      setText("layers-step-text", "Перед запуском модели нужно подготовить входные слои для этой территории и периода.");
      setText("model-step-text", "Этап откроется после подготовки расчётных слоёв.");
      setText("model-stage-title", "Сначала подготовьте расчётные слои");
      setText("model-run-status", "ожидает слои");
      return;
    }

    const prepared = context.preparedRun;
    if (prepared) {
      setText("layers-step-text", `Слои подготовлены: ${prepared.prepared_sources || 0} / ${prepared.source_count || 0}. Контур готов для запуска модели.`);
    } else {
      setText("layers-step-text", "Слои подготовлены. Контур готов для запуска модели.");
    }

    if (isCompleted) {
      setStepState(workflowSteps.model, "done");
      setText("model-step-text", "Модельный расчёт завершён, результат готов к просмотру.");
    } else if (isRunning) {
      setStepState(workflowSteps.model, "running");
      setText("model-step-text", "Идёт модельная обработка и формирование итогового emission_index.");
    } else {
      setStepState(workflowSteps.model, "current");
      setText("model-step-text", "Можно запускать модельную обработку и формировать итоговый emission_index.");
    }
  }

  function updateLog(logs) {
    const log = document.getElementById("model-run-log");
    if (!log) {
      return;
    }
    log.innerHTML = "";
    if (!logs || logs.length === 0) {
      const item = document.createElement("li");
      item.textContent = context.layersReady
        ? "Модель подготовлена к запуску."
        : "Запустите подготовку слоёв в расчётном контуре, затем вернитесь к модели.";
      log.appendChild(item);
      return;
    }

    logs.forEach((entry) => {
      const item = document.createElement("li");
      item.innerHTML = `<span>${entry.time}</span>${entry.message}`;
      log.appendChild(item);
    });
  }

  function updateResult(result, status) {
    if (!result) {
      return;
    }
    setText("model-result-status", status === "completed" ? "расчёт выполнен" : "модель в работе");
    setText("model-emission-index", status === "completed" ? `${result.emission_index} / 100` : "рассчитывается");
    setText("model-cell-count", result.cell_count || "-");
  }

  function updateRun(payload) {
    if (!payload) {
      syncWorkflow(null);
      updateLog([]);
      return;
    }

    setText("model-run-id", payload.id);
    setText("model-run-status", payload.status === "completed" ? "готово" : "в работе");
    setText("model-stage-title", payload.stage ? payload.stage.title : "Расчёт выполняется");
    setProgress(payload.progress || 0);
    updateLog(payload.logs || []);
    updateResult(payload.result, payload.status);
    syncWorkflow(payload);

    runCard.classList.toggle("is-completed", payload.status === "completed");
    runCard.classList.toggle("is-running", payload.status !== "completed");
    if (resultLink) {
      resultLink.classList.toggle("is-hidden", payload.status === "completed");
      resultLink.classList.toggle("is-disabled", payload.status !== "completed");
    }
    if (startButton && context.layersReady) {
      if (payload.status === "completed") {
        startButton.disabled = false;
        startButton.textContent = "Открыть карточку результата";
        startButton.dataset.action = "result";
      } else {
        startButton.disabled = true;
        startButton.textContent = "Расчёт выполняется";
        startButton.dataset.action = "running";
      }
    }
  }

  async function fetchRun(runId) {
    const response = await fetch(`/api/model-runs/${runId}`);
    if (!response.ok) {
      throw new Error("Не удалось получить состояние модели");
    }
    return response.json();
  }

  function pollRun(runId) {
    window.clearInterval(window.agroModelTimer);
    window.agroModelTimer = window.setInterval(async () => {
      try {
        const payload = await fetchRun(runId);
        updateRun(payload);
        if (payload.status === "completed") {
          window.clearInterval(window.agroModelTimer);
        }
      } catch (error) {
        window.clearInterval(window.agroModelTimer);
        setText("model-run-status", "ошибка");
      }
    }, 500);
  }

  async function startRun() {
    if (startButton && startButton.dataset.action === "result") {
      window.location.href = context.resultUrl || (resultLink ? resultLink.href : `/account/calculations/${calculationId}`);
      return;
    }

    if (!context.layersReady) {
      setText("model-run-status", "ожидает слои");
      setText("model-stage-title", "Сначала подготовьте расчётные слои");
      if (context.contourUrl) {
        window.location.href = context.contourUrl;
      }
      return;
    }

    if (startButton) {
      startButton.disabled = true;
      startButton.textContent = "Модель запускается";
      startButton.dataset.action = "running";
    }

    try {
      const response = await fetch(`/api/calculations/${calculationId}/model/start`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: "{}",
      });
      const payload = await response.json();
      if (!response.ok) {
        if (payload.code === "layers_required") {
          setLayersReady(false);
          syncWorkflow(null);
          updateLog([]);
          window.location.href = payload.contour_url || context.contourUrl;
          return;
        }
        throw new Error(payload.error || "Не удалось запустить модель");
      }
      updateRun(payload);
      pollRun(payload.id);
    } catch (error) {
      setText("model-run-status", "ошибка запуска");
    } finally {
      window.setTimeout(() => {
        if (startButton && context.layersReady) {
          startButton.textContent = "Расчёт выполняется";
          startButton.dataset.action = "running";
        }
      }, 500);
    }
  }

  if (startButton) {
    startButton.addEventListener("click", startRun);
  }

  setLayersReady(context.layersReady);
  if (window.AGRO_MODEL_INITIAL) {
    updateRun(window.AGRO_MODEL_INITIAL);
    if (window.AGRO_MODEL_INITIAL.status !== "completed") {
      pollRun(window.AGRO_MODEL_INITIAL.id);
    }
  } else {
    updateRun(null);
  }
})();

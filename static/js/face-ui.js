/**
 * SnapClass Face Attendance UI Controller
 * Manages live webcam access, periodic face detection, multi-frame liveness
 * capture, duplicate-safe face enrollment, and attendance verification.
 */

(function () {
  "use strict";

  const videoEl = document.getElementById("faceVideo");
  const canvasEl = document.getElementById("faceCanvas");
  const placeholderEl = document.getElementById("cameraPlaceholder");
  const reticleEl = document.getElementById("faceReticle");
  const statusBanner = document.getElementById("faceStatusAlert");

  const startBtn = document.getElementById("startCameraBtn");
  const stopBtn = document.getElementById("stopCameraBtn");
  const verifyBtn = document.getElementById("verifyFaceBtn");
  const enrollBtn = document.getElementById("enrollFaceBtn");
  const classSelect = document.getElementById("faceClassSelect");
  const livenessBadge = document.getElementById("livenessBadge");
  const resultBox = document.getElementById("faceResultPanel");

  if (!videoEl || !startBtn) return;

  let activeStream = null;
  let detectTimer = null;
  let detectInFlight = false;
  let isBusy = false;
  let isEnrolled = false;

  function setStatus(message, variant) {
    if (!statusBanner) return;
    statusBanner.className = "alert alert-" + (variant || "info");
    statusBanner.textContent = message;
    statusBanner.classList.remove("hidden");
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function refreshFaceStatus() {
    try {
      const res = await fetch("/api/face/status");
      if (!res.ok) return;
      const data = await res.json();
      isEnrolled = Boolean(data.enrolled);
      if (enrollBtn) {
        enrollBtn.textContent = isEnrolled
          ? "Update Enrolled Face Profile"
          : "Register Face Profile";
      }
      if (resultBox && data.enrolled && data.profile) {
        resultBox.innerHTML =
          '<strong style="font-size: 0.92rem;">Face Profile Ready</strong>' +
          '<p class="card-subtitle" style="margin-top: 0.25rem;">' +
          "Enrolled using <strong>" +
          escapeHtml(data.profile.model_name) +
          "</strong> (" +
          escapeHtml(data.profile.sample_count) +
          " frame sample(s)). Select a class and click Verify to mark attendance.</p>";
      }
    } catch (err) {
      // Non-fatal on initial load
    }
  }

  async function startCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus(
        "Camera API is unavailable in this browser or requires a secure localhost/HTTPS context.",
        "danger"
      );
      return;
    }

    try {
      activeStream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } },
        audio: false,
      });

      videoEl.srcObject = activeStream;
      await videoEl.play();

      placeholderEl.classList.add("hidden");
      reticleEl.classList.remove("hidden");
      startBtn.disabled = true;
      stopBtn.disabled = false;
      verifyBtn.disabled = false;
      if (enrollBtn) enrollBtn.disabled = false;

      if (livenessBadge) {
        livenessBadge.className = "badge badge-blue";
        livenessBadge.textContent = "Camera Active — Detecting Face...";
      }

      setStatus("Webcam connected. Position your face clearly in good lighting.", "success");
      startLiveDetectionLoop();
    } catch (error) {
      let msg = "Unable to access webcam.";
      if (error.name === "NotAllowedError" || error.name === "PermissionDeniedError") {
        msg = "Camera permission was denied. Please allow camera access in your browser settings.";
      } else if (error.name === "NotFoundError" || error.name === "DevicesNotFoundError") {
        msg = "No webcam device was detected on this system.";
      } else if (error.name === "NotReadableError") {
        msg = "Webcam is currently in use by another application.";
      }
      setStatus(msg, "danger");
    }
  }

  function stopCamera() {
    if (detectTimer) {
      clearInterval(detectTimer);
      detectTimer = null;
    }
    if (activeStream) {
      activeStream.getTracks().forEach(function (track) {
        track.stop();
      });
      activeStream = null;
    }
    videoEl.srcObject = null;
    placeholderEl.classList.remove("hidden");
    reticleEl.classList.add("hidden");
    startBtn.disabled = false;
    stopBtn.disabled = true;
    verifyBtn.disabled = true;
    if (enrollBtn) enrollBtn.disabled = true;

    if (livenessBadge) {
      livenessBadge.className = "badge badge-neutral";
      livenessBadge.textContent = "Camera Idle";
    }
  }

  function captureFrameDataUrl() {
    if (!activeStream || !videoEl.videoWidth) {
      setStatus("Please start the webcam before capturing a frame.", "warning");
      return null;
    }
    canvasEl.width = videoEl.videoWidth;
    canvasEl.height = videoEl.videoHeight;
    const ctx = canvasEl.getContext("2d");
    ctx.drawImage(videoEl, 0, 0, canvasEl.width, canvasEl.height);
    return canvasEl.toDataURL("image/jpeg", 0.9);
  }

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  async function captureBurstFrames(count, delayMs) {
    const frames = [];
    for (let i = 0; i < count; i++) {
      const frame = captureFrameDataUrl();
      if (!frame) return null;
      frames.push(frame);
      if (i < count - 1) {
        await sleep(delayMs);
      }
    }
    return frames;
  }

  function startLiveDetectionLoop() {
    if (detectTimer) clearInterval(detectTimer);
    detectTimer = setInterval(async function () {
      if (!activeStream || !videoEl.videoWidth || detectInFlight || isBusy) return;
      const frame = captureFrameDataUrl();
      if (!frame) return;

      detectInFlight = true;
      try {
        const res = await fetch("/api/face/detect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ image: frame }),
        });
        const data = await res.json();
        if (livenessBadge) {
          if (data.detected) {
            livenessBadge.className = "badge badge-success";
            livenessBadge.textContent = "Face Detected — Ready";
            reticleEl.style.borderColor = "#10b981";
          } else {
            livenessBadge.className = "badge badge-warning";
            livenessBadge.textContent =
              data.face_count > 1 ? "Multiple Faces Detected" : "Align Face Inside Oval";
            reticleEl.style.borderColor = "rgba(167, 139, 250, 0.85)";
          }
        }
      } catch (err) {
        // Ignore transient polling errors
      } finally {
        detectInFlight = false;
      }
    }, 1200);
  }

  startBtn.addEventListener("click", startCamera);
  stopBtn.addEventListener("click", stopCamera);

  verifyBtn.addEventListener("click", async function () {
    if (!classSelect || !classSelect.value) {
      setStatus("Please select a class/subject before verifying attendance.", "warning");
      return;
    }

    verifyBtn.disabled = true;
    isBusy = true;
    setStatus("Capturing live frames for liveness & face verification...", "info");

    try {
      const frames = await captureBurstFrames(2, 260);
      if (!frames) return;

      const res = await fetch("/api/face/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          class_id: classSelect.value,
          images: frames,
        }),
      });
      const data = await res.json();

      if (!res.ok) {
        setStatus(data.error || "Face verification failed.", res.status === 409 ? "warning" : "danger");
        if (resultBox) {
          resultBox.innerHTML =
            '<strong style="font-size: 0.92rem;">Verification Status</strong>' +
            '<p class="card-subtitle" style="margin-top: 0.25rem;">' +
            escapeHtml(data.error || "Verification unsuccessful.") +
            (typeof data.confidence === "number"
              ? " (Similarity: " + (data.confidence * 100).toFixed(1) + "%)"
              : "") +
            "</p>";
        }
        return;
      }

      setStatus(data.message || "Attendance marked!", "success");
      if (resultBox) {
        resultBox.innerHTML =
          '<strong style="font-size: 0.92rem; color: var(--success-600);">Verified &amp; Attendance Recorded</strong>' +
          '<p class="card-subtitle" style="margin-top: 0.25rem;">' +
          escapeHtml(data.message) +
          " Confidence: <strong>" +
          ((data.confidence || 0) * 100).toFixed(1) +
          "%</strong>.</p>";
      }
    } catch (err) {
      setStatus("Network error while verifying face attendance.", "danger");
    } finally {
      isBusy = false;
      if (activeStream) verifyBtn.disabled = false;
    }
  });

  if (enrollBtn) {
    enrollBtn.addEventListener("click", async function () {
      const consentCheck = document.getElementById("faceConsentCheck");
      if (consentCheck && !consentCheck.checked) {
        setStatus("Please confirm biometric consent before registering your facial profile.", "warning");
        return;
      }

      let allowUpdate = false;
      if (isEnrolled) {
        allowUpdate = window.confirm(
          "Your face profile is already registered. Do you want to update your stored face embedding?"
        );
        if (!allowUpdate) {
          setStatus("Kept existing face profile (duplicate registration prevented).", "info");
          return;
        }
      }

      enrollBtn.disabled = true;
      isBusy = true;
      setStatus("Capturing multi-frame face samples for secure embedding enrollment...", "purple");

      try {
        const frames = await captureBurstFrames(3, 220);
        if (!frames) return;

        const res = await fetch("/api/face/enroll", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            images: frames,
            allow_update: allowUpdate,
            consent: consentCheck ? consentCheck.checked : true,
          }),
        });
        const data = await res.json();

        if (!res.ok) {
          setStatus(data.error || "Face enrollment failed.", res.status === 409 ? "warning" : "danger");
          return;
        }

        isEnrolled = true;
        enrollBtn.textContent = "Update Enrolled Face Profile";
        setStatus(data.message || "Face profile enrolled successfully!", "success");
        if (resultBox && data.profile) {
          resultBox.innerHTML =
            '<strong style="font-size: 0.92rem; color: var(--blue-700);">Face Profile Enrolled</strong>' +
            '<p class="card-subtitle" style="margin-top: 0.25rem;">Model: <strong>' +
            escapeHtml(data.profile.model_name) +
            "</strong> · Samples: " +
            escapeHtml(data.profile.sample_count) +
            ".</p>";
        }
      } catch (err) {
        setStatus("Network error while enrolling face profile.", "danger");
      } finally {
        isBusy = false;
        if (activeStream) enrollBtn.disabled = false;
      }
    });
  }

  refreshFaceStatus();
  window.addEventListener("beforeunload", stopCamera);
})();

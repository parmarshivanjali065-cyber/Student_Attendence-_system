/**
 * SnapClass Voice Biometric UI Controller
 * Captures live microphone PCM audio, encodes 16 kHz mono WAV recordings,
 * draws real-time waveform, fetches server-issued randomized challenges,
 * and connects to SpeechBrain ECAPA-TDNN enrollment & verification APIs.
 */

(function () {
  "use strict";

  const waveformCanvas = document.getElementById("voiceWaveform");
  const challengeText = document.getElementById("challengePhrase");
  const newChallengeBtn = document.getElementById("newChallengeBtn");
  const recordBtn = document.getElementById("recordVoiceBtn");
  const stopBtn = document.getElementById("stopVoiceBtn");
  const verifyBtn = document.getElementById("verifyVoiceBtn");
  const enrollBtn = document.getElementById("enrollVoiceBtn");
  const playbackEl = document.getElementById("voicePlayback");
  const statusBanner = document.getElementById("voiceStatusAlert");
  const classSelect = document.getElementById("voiceClassSelect");
  const timerEl = document.getElementById("recordingTimer");
  const sampleCountEl = document.getElementById("voiceSampleCount");
  const enrollProgressEl = document.getElementById("voiceEnrollProgress");

  if (!waveformCanvas || !recordBtn) return;

  const TARGET_SR = 16000;
  const REQUIRED_ENROLL_SAMPLES = 3;

  let mediaStream = null;
  let audioContext = null;
  let scriptNode = null;
  let pcmChunks = [];
  let inputSampleRate = 44100;
  let recordedBlob = null;
  let recordedDataUrl = null;
  let animationFrameId = null;
  let timerInterval = null;
  let secondsElapsed = 0;

  let currentChallengeId = null;
  let isEnrolled = false;
  let enrolledSamplesBuffer = [];

  function setStatus(message, variant) {
    if (!statusBanner) return;
    statusBanner.className = "alert alert-" + (variant || "info");
    statusBanner.textContent = message;
    statusBanner.classList.remove("hidden");
  }

  async function refreshVoiceStatus() {
    try {
      const res = await fetch("/api/voice/status");
      if (!res.ok) return;
      const data = await res.json();
      isEnrolled = Boolean(data.enrolled);
      if (isEnrolled && enrollProgressEl && sampleCountEl) {
        sampleCountEl.textContent = "Enrolled (" + (data.profile ? data.profile.sample_count : 1) + " samples)";
        enrollProgressEl.style.width = "100%";
      }
      if (enrollBtn) {
        enrollBtn.textContent = isEnrolled ? "Update Voice Profile" : "Register Voice Sample";
      }
    } catch (err) {
      // Non-fatal
    }
  }

  async function fetchServerChallenge() {
    try {
      const res = await fetch("/api/voice/challenge");
      if (!res.ok) return;
      const data = await res.json();
      currentChallengeId = data.challenge_id || null;
      if (challengeText && data.phrase) {
        challengeText.textContent = '"' + data.phrase + '"';
      }
    } catch (err) {
      setStatus("Could not fetch randomized spoken challenge from server.", "warning");
    }
  }

  function drawIdleWaveform() {
    const ctx = waveformCanvas.getContext("2d");
    const w = waveformCanvas.width;
    const h = waveformCanvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "#8b5cf6";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, h / 2);
    ctx.lineTo(w, h / 2);
    ctx.stroke();
  }

  function drawLiveWaveform(analyser) {
    const ctx = waveformCanvas.getContext("2d");
    const bufferLength = analyser.frequencyBinCount;
    const dataArray = new Uint8Array(bufferLength);

    function render() {
      animationFrameId = requestAnimationFrame(render);
      analyser.getByteTimeDomainData(dataArray);

      const w = waveformCanvas.width;
      const h = waveformCanvas.height;
      ctx.clearRect(0, 0, w, h);

      ctx.lineWidth = 2.5;
      ctx.strokeStyle = "#a78bfa";
      ctx.beginPath();

      const sliceWidth = w / bufferLength;
      let x = 0;
      for (let i = 0; i < bufferLength; i++) {
        const v = dataArray[i] / 128.0;
        const y = (v * h) / 2;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
        x += sliceWidth;
      }
      ctx.lineTo(w, h / 2);
      ctx.stroke();
    }
    render();
  }

  function mergeAndDownsample(chunks, sourceRate, targetRate) {
    let totalLen = 0;
    chunks.forEach(function (c) {
      totalLen += c.length;
    });
    const merged = new Float32Array(totalLen);
    let offset = 0;
    chunks.forEach(function (c) {
      merged.set(c, offset);
      offset += c.length;
    });

    if (sourceRate === targetRate) return merged;
    const ratio = sourceRate / targetRate;
    const newLength = Math.max(1, Math.round(merged.length / ratio));
    const result = new Float32Array(newLength);
    for (let i = 0; i < newLength; i++) {
      const idx = Math.min(merged.length - 1, Math.floor(i * ratio));
      result[i] = merged[idx];
    }
    return result;
  }

  function encodeWavBlob(samples, sampleRate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);

    function writeString(pos, str) {
      for (let i = 0; i < str.length; i++) {
        view.setUint8(pos + i, str.charCodeAt(i));
      }
    }

    writeString(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeString(8, "WAVE");
    writeString(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, 1, true); // Mono
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(36, "data");
    view.setUint32(40, samples.length * 2, true);

    let offset = 44;
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }
    return new Blob([view], { type: "audio/wav" });
  }

  function blobToDataUrl(blob) {
    return new Promise(function (resolve, reject) {
      const reader = new FileReader();
      reader.onloadend = function () {
        resolve(reader.result);
      };
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
  }

  async function startRecording() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus(
        "Microphone API is unavailable in this browser or requires a secure localhost/HTTPS context.",
        "danger"
      );
      return;
    }

    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      pcmChunks = [];
      recordedBlob = null;
      recordedDataUrl = null;

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      audioContext = new AudioCtx();
      inputSampleRate = audioContext.sampleRate || 44100;

      const source = audioContext.createMediaStreamSource(mediaStream);
      const analyser = audioContext.createAnalyser();
      analyser.fftSize = 1024;
      scriptNode = audioContext.createScriptProcessor(4096, 1, 1);

      scriptNode.onaudioprocess = function (event) {
        const channel = event.inputBuffer.getChannelData(0);
        pcmChunks.push(new Float32Array(channel));
      };

      source.connect(analyser);
      analyser.connect(scriptNode);
      scriptNode.connect(audioContext.destination);
      drawLiveWaveform(analyser);

      recordBtn.disabled = true;
      stopBtn.disabled = false;
      verifyBtn.disabled = true;
      if (enrollBtn) enrollBtn.disabled = true;

      secondsElapsed = 0;
      if (timerEl) timerEl.textContent = "00:00";
      timerInterval = setInterval(function () {
        secondsElapsed += 1;
        const mins = String(Math.floor(secondsElapsed / 60)).padStart(2, "0");
        const secs = String(secondsElapsed % 60).padStart(2, "0");
        if (timerEl) timerEl.textContent = mins + ":" + secs;
      }, 1000);

      setStatus("Recording... Read the randomized challenge phrase clearly.", "purple");
    } catch (error) {
      let msg = "Unable to access microphone.";
      if (error.name === "NotAllowedError" || error.name === "PermissionDeniedError") {
        msg = "Microphone permission was denied. Please allow microphone access in your browser.";
      } else if (error.name === "NotFoundError" || error.name === "DevicesNotFoundError") {
        msg = "No microphone device was detected on this system.";
      } else if (error.name === "NotReadableError") {
        msg = "Microphone is currently in use by another application.";
      }
      setStatus(msg, "danger");
    }
  }

  async function stopRecording() {
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    if (animationFrameId) {
      cancelAnimationFrame(animationFrameId);
      animationFrameId = null;
    }
    if (scriptNode) {
      scriptNode.disconnect();
      scriptNode = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach(function (t) {
        t.stop();
      });
      mediaStream = null;
    }
    if (audioContext) {
      await audioContext.close().catch(function () {});
      audioContext = null;
    }

    drawIdleWaveform();
    recordBtn.disabled = false;
    stopBtn.disabled = true;

    if (pcmChunks.length === 0) {
      setStatus("No audio captured. Please try recording again.", "warning");
      return;
    }

    const downsampled = mergeAndDownsample(pcmChunks, inputSampleRate, TARGET_SR);
    recordedBlob = encodeWavBlob(downsampled, TARGET_SR);
    recordedDataUrl = await blobToDataUrl(recordedBlob);

    if (playbackEl) {
      playbackEl.src = URL.createObjectURL(recordedBlob);
      playbackEl.classList.remove("hidden");
    }

    verifyBtn.disabled = false;
    if (enrollBtn) enrollBtn.disabled = false;
    setStatus(
      "Voice sample recorded (" + (recordedBlob.size / 1024).toFixed(1) + " KB WAV). Ready.",
      "success"
    );
  }

  drawIdleWaveform();
  fetchServerChallenge();
  refreshVoiceStatus();

  if (newChallengeBtn) {
    newChallengeBtn.addEventListener("click", fetchServerChallenge);
  }
  recordBtn.addEventListener("click", startRecording);
  stopBtn.addEventListener("click", stopRecording);

  verifyBtn.addEventListener("click", async function () {
    if (!classSelect || !classSelect.value) {
      setStatus("Please select a class/subject before verifying attendance.", "warning");
      return;
    }
    if (!recordedDataUrl) {
      setStatus("Please record your voice sample first.", "warning");
      return;
    }

    verifyBtn.disabled = true;
    setStatus("Verifying speaker embedding & anti-replay challenge...", "purple");

    try {
      const res = await fetch("/api/voice/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          class_id: classSelect.value,
          challenge_id: currentChallengeId,
          audio: recordedDataUrl,
        }),
      });
      const data = await res.json();

      if (!res.ok) {
        const extra =
          typeof data.confidence === "number"
            ? " (Similarity: " + (data.confidence * 100).toFixed(1) + "%)"
            : "";
        setStatus((data.error || "Voice verification failed.") + extra, res.status === 409 ? "warning" : "danger");
      } else {
        setStatus(
          (data.message || "Voiceprint verified!") +
            " (Confidence: " +
            ((data.confidence || 0) * 100).toFixed(1) +
            "%)",
          "success"
        );
      }

      // Single-use challenge was consumed; request a fresh phrase for next attempt
      await fetchServerChallenge();
    } catch (err) {
      setStatus("Network error while verifying voiceprint.", "danger");
    } finally {
      verifyBtn.disabled = false;
    }
  });

  if (enrollBtn) {
    enrollBtn.addEventListener("click", async function () {
      const consentCheck = document.getElementById("voiceConsentCheck");
      if (consentCheck && !consentCheck.checked) {
        setStatus("Please confirm biometric consent before registering your voiceprint.", "warning");
        return;
      }
      if (!recordedDataUrl) {
        setStatus("Please record a voice sample first.", "warning");
        return;
      }

      let allowUpdate = false;
      if (isEnrolled && enrolledSamplesBuffer.length === 0) {
        allowUpdate = window.confirm(
          "Your voice profile is already registered. Replace it with new enrollment samples?"
        );
        if (!allowUpdate) {
          setStatus("Kept existing voice profile (duplicate registration prevented).", "info");
          return;
        }
      } else if (isEnrolled) {
        allowUpdate = true;
      }

      enrolledSamplesBuffer.push(recordedDataUrl);
      const count = enrolledSamplesBuffer.length;
      if (sampleCountEl) sampleCountEl.textContent = count + " / " + REQUIRED_ENROLL_SAMPLES + " Recorded";
      if (enrollProgressEl) enrollProgressEl.style.width = Math.min(100, (count / REQUIRED_ENROLL_SAMPLES) * 100) + "%";

      if (count < REQUIRED_ENROLL_SAMPLES) {
        recordedDataUrl = null;
        recordedBlob = null;
        enrollBtn.disabled = true;
        verifyBtn.disabled = true;
        setStatus(
          "Sample " + count + " of " + REQUIRED_ENROLL_SAMPLES + " captured! Record the next spoken phrase.",
          "info"
        );
        await fetchServerChallenge();
        return;
      }

      enrollBtn.disabled = true;
      setStatus("Generating averaged speaker voiceprint embedding...", "purple");

      try {
        const res = await fetch("/api/voice/enroll", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            audios: enrolledSamplesBuffer,
            allow_update: allowUpdate,
            consent: consentCheck ? consentCheck.checked : true,
          }),
        });
        const data = await res.json();

        if (!res.ok) {
          enrolledSamplesBuffer = [];
          if (sampleCountEl) sampleCountEl.textContent = "0 / 3 Recorded";
          if (enrollProgressEl) enrollProgressEl.style.width = "0%";
          setStatus(data.error || "Voice enrollment failed.", res.status === 409 ? "warning" : "danger");
          return;
        }

        isEnrolled = true;
        enrolledSamplesBuffer = [];
        enrollBtn.textContent = "Update Voice Profile";
        setStatus(data.message || "Voice biometric profile enrolled securely!", "success");
      } catch (err) {
        setStatus("Network error while enrolling voice profile.", "danger");
      } finally {
        enrollBtn.disabled = false;
      }
    });
  }

  window.addEventListener("beforeunload", stopRecording);
})();

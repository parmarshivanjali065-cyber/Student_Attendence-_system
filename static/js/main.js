/**
 * SnapClass Shared Frontend Utilities
 * Handles navigation, role tabs, form validation, modals, and toast alerts.
 * Note: Never stores secrets or generates fake attendance records.
 */

(function () {
  "use strict";

  // 1. Mobile navigation menu toggle
  const navToggle = document.getElementById("navToggle");
  const navMenu = document.getElementById("navMenu");

  if (navToggle && navMenu) {
    navToggle.addEventListener("click", function () {
      const isOpen = navMenu.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  // 2. Highlight active navigation link based on current Flask route
  const currentPath = window.location.pathname.replace(/\.html$/, "") || "/";
  document.querySelectorAll(".nav-link").forEach(function (link) {
    const href = (link.getAttribute("href") || "").replace(/\.html$/, "");
    if (href === currentPath || (currentPath === "/index" && href === "/")) {
      link.classList.add("active");
    }
  });

  // 3. Password visibility toggle buttons
  document.querySelectorAll("[data-toggle-password]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;

      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
    });
  });

  // 4. Role switcher tabs on Login & Register pages
  const roleTabs = document.querySelectorAll("[data-role-tab]");
  const roleInput = document.getElementById("selectedRole");
  const rollGroup = document.getElementById("rollNumberGroup");
  const deptGroup = document.getElementById("departmentGroup");
  const adminInviteGroup = document.getElementById("adminInviteGroup");
  const loginIdentifierLabel = document.getElementById("loginIdentifierLabel");
  const loginIdentifierInput = document.getElementById("loginIdentifier");

  if (roleTabs.length > 0 && roleInput) {
    roleTabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        const role = tab.getAttribute("data-role-tab");
        roleTabs.forEach(function (t) {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        roleInput.value = role;

        // Show student-specific fields only when Student role is selected
        if (rollGroup) {
          rollGroup.classList.toggle("hidden", role !== "student");
        }
        if (deptGroup) {
          deptGroup.classList.toggle("hidden", role !== "student");
        }
        if (adminInviteGroup) {
          adminInviteGroup.classList.toggle("hidden", role !== "admin");
        }
        if (loginIdentifierLabel && loginIdentifierInput) {
          if (role === "admin") {
            loginIdentifierLabel.textContent = "Admin Email";
            loginIdentifierInput.placeholder = "e.g., admin@college.edu";
          } else {
            loginIdentifierLabel.textContent = "Email or Roll Number";
            loginIdentifierInput.placeholder = "e.g., student@college.edu or CS2026-042";
          }
        }
      });
    });
  }

  // 5. Generic Modal open/close handlers
  document.querySelectorAll("[data-open-modal]").forEach(function (trigger) {
    trigger.addEventListener("click", function () {
      const modalId = trigger.getAttribute("data-open-modal");
      const modal = document.getElementById(modalId);
      if (modal) modal.classList.remove("hidden");
    });
  });

  document.querySelectorAll("[data-close-modal]").forEach(function (closer) {
    closer.addEventListener("click", function () {
      const modal = closer.closest(".modal-backdrop");
      if (modal) modal.classList.add("hidden");
    });
  });

  // Close modal when clicking backdrop
  document.querySelectorAll(".modal-backdrop").forEach(function (backdrop) {
    backdrop.addEventListener("click", function (event) {
      if (event.target === backdrop) {
        backdrop.classList.add("hidden");
      }
    });
  });

  // 6. Connect Login, Register, Logout, and Dashboards to Flask APIs
  const loginForm = document.getElementById("loginForm");
  if (loginForm) {
    loginForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const alertBox = document.getElementById("formFeedback");
      const submitBtn = loginForm.querySelector('button[type="submit"]');
      const payload = Object.fromEntries(new FormData(loginForm).entries());

      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert(alertBox, data.error || "Sign in failed.", "danger");
          return;
        }
        showAlert(alertBox, data.message || "Signed in! Redirecting...", "success");
        window.location.href = data.redirect_to || "/";
      } catch (err) {
        showAlert(alertBox, "Network error while contacting the server.", "danger");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  const registerForm = document.getElementById("registerForm");
  if (registerForm) {
    registerForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const alertBox = document.getElementById("formFeedback");
      const submitBtn = registerForm.querySelector('button[type="submit"]');
      const payload = Object.fromEntries(new FormData(registerForm).entries());

      if (payload.password !== payload.confirm_password) {
        showAlert(alertBox, "Passwords do not match. Please re-enter.", "danger");
        return;
      }

      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert(alertBox, data.error || "Registration failed.", "danger");
          return;
        }
        showAlert(alertBox, data.message || "Account registered! Redirecting to login...", "success");
        setTimeout(function () {
          window.location.href = "/login";
        }, 900);
      } catch (err) {
        showAlert(alertBox, "Network error while contacting the server.", "danger");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  document.querySelectorAll("[data-logout-btn]").forEach(function (btn) {
    btn.addEventListener("click", async function (event) {
      event.preventDefault();
      try {
        const res = await fetch("/api/auth/logout", { method: "POST" });
        const data = await res.json();
        window.location.href = data.redirect_to || "/login";
      } catch (err) {
        window.location.href = "/login";
      }
    });
  });

  function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Hydrate Student Dashboard from GET /api/student/dashboard
  const studentNameEl = document.getElementById("studentNameDisplay");
  if (studentNameEl) {
    fetch("/api/student/dashboard")
      .then(function (res) {
        if (res.status === 401) {
          window.location.href = "/login";
          return null;
        }
        return res.json();
      })
      .then(function (data) {
        if (!data || !data.student) return;
        const s = data.student;
        const stats = data.stats || {};
        studentNameEl.innerHTML =
          'Welcome, <span style="color: var(--blue-600);">' + escapeHtml(s.full_name) + "</span>";
        const rollEl = document.getElementById("studentRollDisplay");
        if (rollEl) {
          rollEl.innerHTML =
            "Roll Number: <strong>" +
            escapeHtml(s.roll_number || "--") +
            "</strong> · Department: <strong>" +
            escapeHtml(s.department || "Not specified") +
            "</strong>";
        }
        setText("totalClassesCount", String(stats.total_classes ?? 0));
        setText(
          "presentClassesCount",
          String((stats.present_classes ?? 0) + (stats.late_classes ?? 0))
        );
        setText("absentClassesCount", String(stats.absent_classes ?? 0));
        const lateNoteEl = document.getElementById("studentLateNote");
        if (lateNoteEl) {
          const lateCount = stats.late_classes ?? 0;
          lateNoteEl.textContent =
            lateCount > 0
              ? "Verified via Face or Voice (" + lateCount + " late)"
              : "Verified via Face or Voice";
        }
        const pct = stats.attendance_percentage;
        setText("attendancePct", pct === null || pct === undefined ? "--%" : pct + "%");
        const bar = document.getElementById("attendanceProgressBar");
        if (bar && typeof pct === "number") {
          bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
        }

        const bio = data.biometric_status || {};
        const faceBadge = document.getElementById("faceStatusBadge");
        if (faceBadge) {
          faceBadge.textContent = bio.face_enrolled ? "Enrolled (Ready)" : "Not enrolled yet";
          faceBadge.style.color = bio.face_enrolled ? "var(--success-600)" : "";
        }
        const voiceBadge = document.getElementById("voiceStatusBadge");
        if (voiceBadge) {
          voiceBadge.textContent = bio.voice_enrolled ? "Enrolled (Ready)" : "Not enrolled yet";
          voiceBadge.style.color = bio.voice_enrolled ? "var(--success-600)" : "";
        }

        const recentBox = document.getElementById("studentRecentAttendance");
        if (recentBox && Array.isArray(data.recent_records) && data.recent_records.length > 0) {
          recentBox.className = "table-responsive";
          recentBox.innerHTML =
            '<table class="data-table"><thead><tr><th>Date</th><th>Class</th><th>Method</th><th>Status</th></tr></thead><tbody>' +
            data.recent_records
              .map(function (r) {
                const clsLabel = r.course_code ? r.course_code + " · " + r.class_name : r.class_id;
                return (
                  "<tr><td>" +
                  escapeHtml(r.attendance_date) +
                  "</td><td>" +
                  escapeHtml(clsLabel) +
                  "</td><td>" +
                  renderMethodBadge(r.verification_method) +
                  "</td><td>" +
                  renderStatusBadge(r.status) +
                  "</td></tr>"
                );
              })
              .join("") +
            "</tbody></table>";
        }
      })
      .catch(function () {
        showToast("Unable to load student profile from server.");
      });
  }

  function renderMethodBadge(method) {
    const m = String(method || "").toLowerCase();
    if (m === "face") return '<span class="badge badge-blue">Face</span>';
    if (m === "voice") return '<span class="badge badge-purple">Voice</span>';
    return '<span class="badge badge-neutral">Manual</span>';
  }

  function renderStatusBadge(status) {
    const s = String(status || "").toLowerCase();
    if (s === "present") return '<span class="badge badge-success">Present</span>';
    if (s === "late") return '<span class="badge badge-warning">Late</span>';
    return '<span class="badge badge-danger">Absent</span>';
  }

  // Hydrate Admin Dashboard from GET /api/admin/overview
  const adminStudentsCountEl = document.getElementById("adminTotalStudents");
  const adminSearchInput = document.getElementById("adminStudentSearch");
  const adminDateFilter = document.getElementById("adminDateFilter");
  const adminMethodFilter = document.getElementById("adminMethodFilter");
  const adminStatusFilter = document.getElementById("adminStatusFilter");

  function buildAdminFilterParams() {
    const params = new URLSearchParams();
    if (adminSearchInput && adminSearchInput.value.trim()) {
      params.set("q", adminSearchInput.value.trim());
    }
    if (adminDateFilter && adminDateFilter.value) {
      params.set("date", adminDateFilter.value);
    }
    if (adminMethodFilter && adminMethodFilter.value) {
      params.set("method", adminMethodFilter.value);
    }
    if (adminStatusFilter && adminStatusFilter.value) {
      params.set("status", adminStatusFilter.value);
    }
    return params;
  }

  async function loadAdminOverview() {
    try {
      const params = buildAdminFilterParams();
      const qs = params.toString();
      const url = "/api/admin/overview" + (qs ? "?" + qs : "");
      const res = await fetch(url);
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      if (!res.ok) return;
      const data = await res.json();
      const stats = data.stats || {};

      if (adminDateFilter && !adminDateFilter.value && data.date) {
        adminDateFilter.value = data.date;
      }

      setText("adminTotalStudents", String(stats.total_students ?? 0));
      setText(
        "adminPresentCount",
        String((stats.present_today ?? 0) + (stats.late_today ?? 0))
      );
      const adminLateNote = document.getElementById("adminLateNote");
      if (adminLateNote) {
        const lateCount = stats.late_today ?? 0;
        adminLateNote.textContent =
          lateCount > 0
            ? "Face + Voice verified (" + lateCount + " late)"
            : "Face + Voice verified";
      }
      setText("adminAbsentCount", String(stats.absent_today ?? 0));
      setText(
        "adminAttendanceRate",
        stats.attendance_percentage === null || stats.attendance_percentage === undefined
          ? "--%"
          : stats.attendance_percentage + "%"
      );

      const dailyBody = document.getElementById("adminDailyRecordsBody");
      if (dailyBody && Array.isArray(data.daily_records)) {
        if (data.daily_records.length === 0) {
          dailyBody.innerHTML =
            '<tr><td colspan="6"><div class="empty-state">' +
            '<p class="empty-state-title">No Daily Attendance Records Found</p>' +
            '<p class="card-subtitle">Verified Face, Voice, or Manual attendance records for this date will appear here.</p>' +
            "</div></td></tr>";
        } else {
          dailyBody.innerHTML = data.daily_records
            .map(function (rec) {
              const clsLabel = rec.course_code
                ? rec.course_code + " · " + rec.class_name
                : rec.class_id;
              return (
                "<tr>" +
                "<td><strong>" + escapeHtml(rec.roll_number || rec.student_id) + "</strong></td>" +
                "<td>" + escapeHtml(rec.student_name) + "</td>" +
                "<td>" + escapeHtml(clsLabel) + "</td>" +
                "<td>" + escapeHtml(rec.attendance_date) + " · " + escapeHtml(rec.time || "--") + "</td>" +
                "<td>" + renderMethodBadge(rec.verification_method) + "</td>" +
                "<td>" + renderStatusBadge(rec.status) + "</td>" +
                "</tr>"
              );
            })
            .join("");
        }
      }

      const studentsBody = document.getElementById("adminStudentsBody");
      if (studentsBody && Array.isArray(data.students)) {
        if (data.students.length === 0) {
          studentsBody.innerHTML =
            '<tr><td colspan="5"><div class="empty-state">' +
            '<p class="empty-state-title">No Registered Students Found</p>' +
            '<p class="card-subtitle">Registered students will appear here.</p>' +
            "</div></td></tr>";
        } else {
          studentsBody.innerHTML = data.students
            .map(function (st) {
              const faceCell = st.face_enrolled
                ? '<span class="badge badge-success">Enrolled</span>'
                : '<span class="badge badge-neutral">Not Enrolled</span>';
              const voiceCell = st.voice_enrolled
                ? '<span class="badge badge-success">Enrolled</span>'
                : '<span class="badge badge-neutral">Not Enrolled</span>';
              return (
                "<tr>" +
                "<td><strong>" + escapeHtml(st.roll_number) + "</strong></td>" +
                "<td>" + escapeHtml(st.full_name) + "</td>" +
                "<td>" + faceCell + "</td>" +
                "<td>" + voiceCell + "</td>" +
                '<td><span class="card-subtitle">' + escapeHtml(st.department || "--") + "</span></td>" +
                "</tr>"
              );
            })
            .join("");
        }
      }
    } catch (err) {
      showToast("Unable to load admin overview.");
    }
  }

  if (adminStudentsCountEl) {
    loadAdminOverview();
    if (adminSearchInput) adminSearchInput.addEventListener("input", loadAdminOverview);
    if (adminDateFilter) adminDateFilter.addEventListener("change", loadAdminOverview);
    if (adminMethodFilter) adminMethodFilter.addEventListener("change", loadAdminOverview);
    if (adminStatusFilter) adminStatusFilter.addEventListener("change", loadAdminOverview);

    const exportDailyBtn = document.getElementById("adminExportDailyCsvBtn");
    if (exportDailyBtn) {
      exportDailyBtn.addEventListener("click", function () {
        const params = buildAdminFilterParams();
        window.location.href = "/api/attendance/export/daily?" + params.toString();
      });
    }
  }

  const manualAttendanceForm = document.getElementById("manualAttendanceForm");
  if (manualAttendanceForm) {
    manualAttendanceForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const alertBox = document.getElementById("manualAttendanceFeedback");
      const formData = new FormData(manualAttendanceForm);
      const payload = Object.fromEntries(formData.entries());
      payload.allow_update = Boolean(document.getElementById("manualAllowUpdate")?.checked);

      try {
        const res = await fetch("/api/attendance/manual", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        showAlert(alertBox, data.error || data.message || "Saved.", res.ok ? "success" : "danger");
        if (res.ok && adminStudentsCountEl) {
          loadAdminOverview();
        }
      } catch (err) {
        showAlert(alertBox, "Network error while saving attendance.", "danger");
      }
    });
  }

  const addClassForm = document.getElementById("addClassForm");
  if (addClassForm) {
    addClassForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const alertBox = document.getElementById("formFeedback");
      const payload = Object.fromEntries(new FormData(addClassForm).entries());
      try {
        const res = await fetch("/api/classes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        showAlert(alertBox, data.error || data.message || "Request processed.", res.ok ? "success" : "danger");
        if (res.ok) {
          addClassForm.reset();
          loadClassDropdowns();
          if (adminStudentsCountEl) loadAdminOverview();
        }
      } catch (err) {
        showAlert(alertBox, "Network error while saving class.", "danger");
      }
    });
  }

  // Hydrate class dropdowns from GET /api/classes
  function loadClassDropdowns() {
    const classSelects = document.querySelectorAll("[data-classes-select], #reportClass");
    if (classSelects.length === 0) return;
    fetch("/api/classes")
      .then(function (res) {
        return res.ok ? res.json() : null;
      })
      .then(function (data) {
        if (!data || !Array.isArray(data.classes)) return;
        classSelects.forEach(function (selectEl) {
          const placeholder = selectEl.querySelector('option[value=""]');
          selectEl.innerHTML = "";
          if (placeholder) selectEl.appendChild(placeholder);
          data.classes.forEach(function (cls) {
            const opt = document.createElement("option");
            opt.value = cls.id;
            opt.textContent = cls.course_code + " · " + cls.class_name;
            selectEl.appendChild(opt);
          });
        });
      })
      .catch(function () {});
  }
  loadClassDropdowns();

  // Hydrate Attendance History Page
  const historyBody = document.getElementById("historyTableBody");
  if (historyBody) {
    const hSearch = document.getElementById("historySearch");
    const hFrom = document.getElementById("historyFromDate");
    const hTo = document.getElementById("historyToDate");
    const hMethod = document.getElementById("historyMethod");
    const hStatus = document.getElementById("historyStatus");

    function buildHistoryParams() {
      const params = new URLSearchParams();
      if (hSearch && hSearch.value.trim()) params.set("q", hSearch.value.trim());
      if (hFrom && hFrom.value) params.set("from_date", hFrom.value);
      if (hTo && hTo.value) params.set("to_date", hTo.value);
      if (hMethod && hMethod.value) params.set("method", hMethod.value);
      if (hStatus && hStatus.value) params.set("status", hStatus.value);
      return params;
    }

    async function loadHistory() {
      try {
        const res = await fetch("/api/attendance/history?" + buildHistoryParams().toString());
        if (res.status === 401) {
          window.location.href = "/login";
          return;
        }
        const data = await res.json();
        const records = data.records || [];
        if (records.length === 0) {
          historyBody.innerHTML =
            '<tr><td colspan="8"><div class="empty-state">' +
            '<p class="empty-state-title">No Matching Attendance Records</p>' +
            '<p class="card-subtitle">Try adjusting your filters or mark attendance first.</p>' +
            "</div></td></tr>";
          return;
        }
        historyBody.innerHTML = records
          .map(function (rec) {
            const clsLabel = rec.course_code
              ? rec.course_code + " · " + rec.class_name
              : rec.class_id;
            const conf =
              typeof rec.confidence_score === "number"
                ? (rec.confidence_score * 100).toFixed(1) + "%"
                : "--";
            return (
              "<tr>" +
              "<td>" + escapeHtml(rec.attendance_date) + "</td>" +
              "<td>" + escapeHtml(rec.time || "--") + "</td>" +
              "<td><strong>" + escapeHtml(rec.roll_number || rec.student_id) + "</strong></td>" +
              "<td>" + escapeHtml(rec.student_name) + "</td>" +
              "<td>" + escapeHtml(clsLabel) + "</td>" +
              "<td>" + renderMethodBadge(rec.verification_method) + "</td>" +
              "<td>" + escapeHtml(conf) + "</td>" +
              "<td>" + renderStatusBadge(rec.status) + "</td>" +
              "</tr>"
            );
          })
          .join("");
      } catch (err) {
        showToast("Unable to load attendance history.");
      }
    }

    loadHistory();
    document.getElementById("applyHistoryFilters")?.addEventListener("click", loadHistory);
    hFrom?.addEventListener("change", loadHistory);
    hTo?.addEventListener("change", loadHistory);
    hMethod?.addEventListener("change", loadHistory);
    hStatus?.addEventListener("change", loadHistory);
    let historyTimer = null;
    hSearch?.addEventListener("input", function () {
      clearTimeout(historyTimer);
      historyTimer = setTimeout(loadHistory, 220);
    });
    document.getElementById("exportHistoryCsvBtn")?.addEventListener("click", function () {
      window.location.href = "/api/attendance/export/daily?" + buildHistoryParams().toString();
    });
  }

  // Hydrate Monthly Reports Page
  const reportsBody = document.getElementById("reportsTableBody");
  if (reportsBody) {
    const rMonth = document.getElementById("reportMonth");
    const rYear = document.getElementById("reportYear");
    const rClass = document.getElementById("reportClass");
    const rSearch = document.getElementById("reportSearch");

    if (rMonth && !rMonth.value) {
      const now = new Date();
      rMonth.value = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0");
    }
    if (rYear && rMonth && rMonth.value && !rYear.value) {
      rYear.value = rMonth.value.split("-")[0];
    }

    rMonth?.addEventListener("change", function () {
      if (rYear && rMonth.value) {
        rYear.value = rMonth.value.split("-")[0];
      }
      loadMonthlyReport();
    });
    rYear?.addEventListener("change", function () {
      if (rMonth && rYear.value.trim()) {
        rMonth.value = "";
      }
      loadMonthlyReport();
    });
    rClass?.addEventListener("change", loadMonthlyReport);

    function buildReportParams() {
      const params = new URLSearchParams();
      if (rMonth && rMonth.value) {
        params.set("month_year", rMonth.value);
      } else if (rYear && rYear.value.trim()) {
        params.set("year", rYear.value.trim());
      }
      if (rClass && rClass.value) params.set("class_id", rClass.value);
      if (rSearch && rSearch.value.trim()) params.set("q", rSearch.value.trim());
      return params;
    }

    async function loadMonthlyReport() {
      try {
        const res = await fetch("/api/reports/monthly?" + buildReportParams().toString());
        if (res.status === 401) {
          window.location.href = "/login";
          return;
        }
        const data = await res.json();
        const summary = data.summary || {};
        setText("reportSessionsHeld", String(summary.sessions_held ?? 0));
        setText(
          "reportAvgAttendance",
          summary.average_attendance_percentage === null ||
            summary.average_attendance_percentage === undefined
            ? "--%"
            : summary.average_attendance_percentage + "%"
        );
        setText("reportFaceCount", String(summary.face_verifications ?? 0));
        setText("reportVoiceCount", String(summary.voice_verifications ?? 0));

        const rows = data.students || [];
        if (rows.length === 0) {
          reportsBody.innerHTML =
            '<tr><td colspan="9"><div class="empty-state">' +
            '<p class="empty-state-title">No Student Report Rows Found</p>' +
            '<p class="card-subtitle">No matching students or attendance records for the selected filters.</p>' +
            "</div></td></tr>";
          return;
        }
        reportsBody.innerHTML = rows
          .map(function (row) {
            const pctStr =
              row.attendance_percentage === null || row.attendance_percentage === undefined
                ? "--%"
                : row.attendance_percentage + "%";
            return (
              "<tr>" +
              "<td><strong>" + escapeHtml(row.roll_number) + "</strong></td>" +
              "<td>" + escapeHtml(row.student_name) + "</td>" +
              "<td>" + escapeHtml(row.total_classes) + "</td>" +
              "<td>" + escapeHtml(row.present) + "</td>" +
              "<td>" + escapeHtml(row.late) + "</td>" +
              "<td>" + escapeHtml(row.absent) + "</td>" +
              "<td>" + escapeHtml(row.face_count) + "</td>" +
              "<td>" + escapeHtml(row.voice_count) + "</td>" +
              '<td><span class="badge badge-blue">' + escapeHtml(pctStr) + "</span></td>" +
              "</tr>"
            );
          })
          .join("");
      } catch (err) {
        showToast("Unable to generate monthly attendance report.");
      }
    }

    loadMonthlyReport();
    document.getElementById("generateReportBtn")?.addEventListener("click", loadMonthlyReport);
    document.getElementById("exportCsvBtn")?.addEventListener("click", function () {
      window.location.href = "/api/attendance/export/monthly?" + buildReportParams().toString();
    });
  }

  // 7. Helper: Display inline alert banner
  function showAlert(container, message, variant) {
    if (!container) {
      showToast(message);
      return;
    }
    container.className = "alert alert-" + (variant || "info");
    container.textContent = message;
    container.classList.remove("hidden");
  }

  // 8. Helper: Toast notification
  function showToast(message) {
    let container = document.getElementById("toastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "toastContainer";
      container.className = "toast-container";
      document.body.appendChild(container);
    }
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    container.appendChild(toast);

    setTimeout(function () {
      toast.remove();
    }, 3800);
  }

  // Sync role-aware dashboard links on shared pages (History / Reports)
  const dashboardLinks = document.querySelectorAll("[data-dashboard-link]");
  if (dashboardLinks.length > 0) {
    fetch("/api/auth/me")
      .then(function (res) {
        return res.ok ? res.json() : null;
      })
      .then(function (data) {
        if (!data || !data.user) return;
        const role = data.user.role;
        const dashUrl = role === "admin" ? "/admin-dashboard" : "/student-dashboard";
        dashboardLinks.forEach(function (el) {
          el.setAttribute("href", dashUrl);
        });
        document.querySelectorAll(".nav-link").forEach(function (link) {
          const href = link.getAttribute("href");
          if (role === "student" && href === "/admin-dashboard") {
            link.parentElement?.classList.add("hidden");
          } else if (role === "admin" && href === "/student-dashboard") {
            link.parentElement?.classList.add("hidden");
          }
        });
      })
      .catch(function () {});
  }

  window.SnapClassUI = {
    showAlert: showAlert,
    showToast: showToast,
  };
})();

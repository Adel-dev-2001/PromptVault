(function () {
    "use strict";

    const STORAGE_KEY = "promptvault_vault_items";
    const MAX_FILE_BYTES = 10 * 1024 * 1024;
    const MAX_IMAGE_PIXELS = 20000000;
    const ALLOWED_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
    const CATEGORY_REGEX = /^[\p{L}\p{M}\p{N}_ \-\u200C\u200D]{1,30}$/u;
    const CATEGORY_HAS_ALNUM = /[\p{L}\p{N}]/u;
    const CATEGORY_ERROR_MSG =
        "Category must be 1-30 characters using letters, combining marks, numbers, spaces, hyphens, underscores, or joiners.";

    const state = {
        prompts: [],
        sort: "newest",
        selectedCat: "",
        showFav: false,
        q: "",
        currentModalText: "",
    };

    let pendingUploadDataUrl = "";

    const staticFallback = document.getElementById("staticFallback");
    const viewGallery = document.getElementById("viewGallery");
    const viewAdd = document.getElementById("viewAdd");
    const viewEdit = document.getElementById("viewEdit");
    const viewAbout = document.getElementById("viewAbout");
    const navGallery = document.getElementById("navGallery");
    const navAbout = document.getElementById("navAbout");
    const flashContainer = document.getElementById("flashContainer");
    const galleryGrid = document.getElementById("galleryGrid");
    const emptyState = document.getElementById("emptyState");
    const emptyStateText = document.getElementById("emptyStateText");
    const resetFiltersBtn = document.getElementById("resetFiltersBtn");
    const filterGroup = document.getElementById("filterGroup");
    const searchInput = document.getElementById("searchInput");
    const searchClearBtn = document.getElementById("searchClearBtn");
    const sortNewest = document.getElementById("sortNewest");
    const sortOldest = document.getElementById("sortOldest");
    const detailsModal = document.getElementById("detailsModal");
    const modalImage = document.getElementById("modalImage");
    const modalCategory = document.getElementById("modalCategory");
    const modalPromptText = document.getElementById("modalPromptText");
    const modalDateText = document.getElementById("modalDateText");
    const modalCharCountText = document.getElementById("modalCharCountText");
    const modalDownloadBtn = document.getElementById("modalDownloadBtn");
    const modalCopyBtn = document.getElementById("modalCopyBtn");
    const modalCloseBtn = document.getElementById("modalCloseBtn");
    const modalController = window.PromptVault
        ? window.PromptVault.createModalController(detailsModal, modalCloseBtn)
        : null;
    const fileInput = document.getElementById("image_file");
    const preview = document.getElementById("preview");
    const fileLabel = document.getElementById("fileLabel");
    const dropArea = document.getElementById("dropArea");

    function createIcon(iconClass) {
        const icon = document.createElement("i");
        icon.className = "fas " + iconClass;
        icon.setAttribute("aria-hidden", "true");
        return icon;
    }

    function isSafeImageDataUrl(url) {
        return (
            typeof url === "string" &&
            /^data:image\/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=]+$/i.test(url)
        );
    }

    function safeImageSrc(url) {
        return isSafeImageDataUrl(url) ? url : "";
    }

    function toTitleCase(str) {
        return str.replace(/\S+/g, function (txt) {
            return txt.charAt(0).toUpperCase() + txt.slice(1).toLowerCase();
        });
    }

    function isValidCategory(name) {
        if (typeof name !== "string") return false;
        const collapsed = name
            .normalize("NFC")
            .replace(/^ +| +$/g, "")
            .replace(/ +/g, " ");
        return (
            collapsed.length > 0 &&
            collapsed.length <= 30 &&
            CATEGORY_REGEX.test(collapsed) &&
            CATEGORY_HAS_ALNUM.test(collapsed)
        );
    }

    function normalizeAndValidateCategory(rawValue) {
        const collapsed = String(rawValue || "")
            .normalize("NFC")
            .replace(/^ +| +$/g, "")
            .replace(/ +/g, " ");
        return toTitleCase(collapsed);
    }

    function buildDownloadFilename(item) {
        const safeSlug = String(item.category || "prompt")
            .toLowerCase()
            .replace(/\s+/g, "-")
            .replace(/[^a-z0-9_-]/g, "");
        const prefix = safeSlug || "prompt";
        const match = String(item.image_path || "").match(
            /^data:image\/(png|jpeg|jpg|gif|webp);base64,/i
        );
        const rawExt = match ? match[1].toLowerCase() : "png";
        const ext = rawExt === "jpeg" ? "jpg" : rawExt;
        return prefix + "-" + item.id + "." + ext;
    }

    function showFlash(message, category) {
        const kind = category === "error" ? "error" : "success";
        const iconClass = kind === "success" ? "fa-check-circle" : "fa-exclamation-circle";
        const flashEl = document.createElement("div");
        flashEl.className = "flash flash-" + kind;
        flashEl.setAttribute("role", "alert");
        const textEl = document.createElement("span");
        textEl.textContent = String(message ?? "");
        flashEl.append(createIcon(iconClass), textEl);
        flashContainer.replaceChildren(flashEl);
        flashContainer.hidden = false;
        window.setTimeout(function () {
            flashContainer.hidden = true;
        }, 4000);
    }

    function loadPrompts() {
        try {
            localStorage.removeItem("promptvault_items_v1");
            const raw = localStorage.getItem(STORAGE_KEY);
            const parsed = raw ? JSON.parse(raw) : [];
            if (!Array.isArray(parsed)) {
                state.prompts = [];
                return;
            }
            state.prompts = parsed.filter(function (item) {
                return (
                    item &&
                    typeof item.id === "number" &&
                    typeof item.prompt_text === "string" &&
                    isValidCategory(item.category) &&
                    isSafeImageDataUrl(item.image_path)
                );
            });
        } catch (_err) {
            state.prompts = [];
        }
    }

    function savePrompts() {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state.prompts));
        } catch (_err) {
            showFlash("Browser localStorage capacity exceeded.", "error");
        }
    }

    function resetUploadSelection(errorMessage) {
        pendingUploadDataUrl = "";
        fileInput.value = "";
        fileLabel.textContent = "Click to browse or drag an image here";
        preview.removeAttribute("src");
        preview.hidden = true;
        if (errorMessage) {
            showFlash(errorMessage, "error");
        }
    }

    function navigateTo(view, itemId) {
        viewGallery.hidden = view !== "gallery";
        viewAdd.hidden = view !== "add";
        viewEdit.hidden = view !== "edit";
        viewAbout.hidden = view !== "about";

        navGallery.classList.toggle("active", view === "gallery");
        navAbout.classList.toggle("active", view === "about");
        if (view === "gallery") {
            navGallery.setAttribute("aria-current", "page");
            navAbout.removeAttribute("aria-current");
        } else if (view === "about") {
            navAbout.setAttribute("aria-current", "page");
            navGallery.removeAttribute("aria-current");
        } else {
            navGallery.removeAttribute("aria-current");
            navAbout.removeAttribute("aria-current");
        }

        if (view === "gallery") {
            renderGallery();
        } else if (view === "add") {
            document.getElementById("addPromptForm").reset();
            document.getElementById("addCharCounter").textContent = "0 chars";
            resetUploadSelection("");
        } else if (view === "edit" && itemId != null) {
            const item = state.prompts.find(function (p) {
                return p.id === itemId;
            });
            if (!item) {
                showFlash("Item not found.", "error");
                navigateTo("gallery");
                return;
            }
            document.getElementById("editItemId").value = String(item.id);
            document.getElementById("editPreviewImg").src = safeImageSrc(item.image_path);
            document.getElementById("edit_prompt_text").value = item.prompt_text;
            document.getElementById("edit_category").value = item.category;
            document.getElementById("editCharCounter").textContent =
                item.prompt_text.length + " chars";
        }
        window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function createFilterChipItem(label, href, filterType, isActive, extraClass, category, icon) {
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.href = href;
        link.className = "filter-chip" + (extraClass ? " " + extraClass : "") + (isActive ? " active" : "");
        link.dataset.filterType = filterType;
        if (category !== null) {
            link.dataset.category = category;
            link.setAttribute("dir", "auto");
        }
        if (isActive) {
            link.setAttribute("aria-current", "true");
        }
        if (icon) {
            link.append(createIcon(icon), document.createTextNode(" "));
        }
        link.appendChild(document.createTextNode(label));
        li.appendChild(link);
        return li;
    }

    function renderFilterChips(categories) {
        const fragment = document.createDocumentFragment();
        const allActive = !state.selectedCat && !state.showFav;
        fragment.appendChild(createFilterChipItem("All", "#all", "all", allActive, "", null, ""));
        fragment.appendChild(
            createFilterChipItem(
                "Favorites",
                "#favorites",
                "favorites",
                state.showFav,
                "fav-chip",
                null,
                "fa-heart"
            )
        );
        categories.forEach(function (cat) {
            const isActive = state.selectedCat === cat && !state.showFav;
            fragment.appendChild(
                createFilterChipItem(
                    cat,
                    "#cat-" + encodeURIComponent(cat),
                    "category",
                    isActive,
                    "",
                    cat,
                    ""
                )
            );
        });
        filterGroup.replaceChildren(fragment);
    }

    function createActionButton(className, title, ariaLabel, action, id, iconClass, textLabel) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = className;
        if (title) btn.title = title;
        if (ariaLabel) btn.setAttribute("aria-label", ariaLabel);
        btn.dataset.action = action;
        btn.dataset.id = String(id);
        if (iconClass) btn.appendChild(createIcon(iconClass));
        if (textLabel) btn.appendChild(document.createTextNode(textLabel));
        return btn;
    }

    function createCardElement(p) {
        const shortAlt =
            p.prompt_text.length > 80 ? p.prompt_text.slice(0, 80) + "..." : p.prompt_text;
        const dateOnly = String(p.timestamp || "").slice(0, 10);
        const safeSrc = safeImageSrc(p.image_path);
        const downloadName = buildDownloadFilename(p);
        const favTitle = p.is_favorite ? "Remove from favorites" : "Mark as favorite";

        const article = document.createElement("article");
        article.className = "card";

        const imageBox = document.createElement("div");
        imageBox.className = "image-box";

        const img = document.createElement("img");
        img.src = safeSrc;
        img.alt = "Prompt artwork: " + shortAlt;
        img.loading = "lazy";
        imageBox.appendChild(img);

        const overlay = document.createElement("div");
        overlay.className = "card-overlay";
        overlay.appendChild(
            createActionButton(
                "overlay-btn",
                "View Details",
                "View prompt details",
                "details",
                p.id,
                "fa-expand-alt",
                ""
            )
        );
        overlay.appendChild(
            createActionButton(
                "overlay-btn",
                "Copy Prompt",
                "Copy prompt text",
                "copy",
                p.id,
                "fa-copy",
                ""
            )
        );
        const downloadLink = document.createElement("a");
        downloadLink.href = safeSrc;
        downloadLink.setAttribute("download", downloadName);
        downloadLink.className = "overlay-btn";
        downloadLink.title = "Download Original";
        downloadLink.setAttribute("aria-label", "Download image");
        downloadLink.appendChild(createIcon("fa-download"));
        overlay.appendChild(downloadLink);
        overlay.appendChild(
            createActionButton("overlay-btn", "Edit Prompt", "Edit prompt", "edit", p.id, "fa-pen", "")
        );
        overlay.appendChild(
            createActionButton(
                "overlay-btn danger",
                "Delete Prompt",
                "Delete prompt entry",
                "delete",
                p.id,
                "fa-trash",
                ""
            )
        );
        imageBox.appendChild(overlay);

        const favForm = document.createElement("div");
        favForm.className = "fav-form";
        const favBtn = createActionButton(
            "fav-btn" + (p.is_favorite ? " is-fav" : ""),
            favTitle,
            "Toggle favorite",
            "favorite",
            p.id,
            "fa-heart",
            ""
        );
        favBtn.setAttribute("aria-pressed", p.is_favorite ? "true" : "false");
        favForm.appendChild(favBtn);
        imageBox.appendChild(favForm);
        article.appendChild(imageBox);

        const content = document.createElement("div");
        content.className = "card-content";

        const metaHeader = document.createElement("div");
        metaHeader.className = "card-meta-header";
        const badge = document.createElement("span");
        badge.className = "category-badge";
        badge.setAttribute("dir", "auto");
        badge.textContent = p.category;
        metaHeader.appendChild(badge);
        metaHeader.appendChild(
            createActionButton("btn-text-copy", "Quick Copy", "Copy prompt", "copy", p.id, "fa-copy", " Copy")
        );
        content.appendChild(metaHeader);

        const promptText = document.createElement("p");
        promptText.className = "prompt-text";
        promptText.setAttribute("dir", "auto");
        promptText.title = p.prompt_text;
        promptText.textContent = p.prompt_text;
        content.appendChild(promptText);

        const cardFooter = document.createElement("div");
        cardFooter.className = "card-footer";
        const ts = document.createElement("span");
        ts.className = "timestamp";
        ts.append(createIcon("fa-clock"), document.createTextNode(" " + dateOnly));
        cardFooter.appendChild(ts);
        const detailsBtn = document.createElement("button");
        detailsBtn.type = "button";
        detailsBtn.className = "card-view-link";
        detailsBtn.dataset.action = "details";
        detailsBtn.dataset.id = String(p.id);
        detailsBtn.append(document.createTextNode("Details "), createIcon("fa-arrow-right"));
        cardFooter.appendChild(detailsBtn);
        content.appendChild(cardFooter);

        article.appendChild(content);
        return article;
    }

    function renderGallery() {
        if (staticFallback) {
            staticFallback.hidden = true;
        }
        const categories = Array.from(
            new Set(
                state.prompts.map(function (p) {
                    return p.category;
                })
            )
        ).sort();
        const favCount = state.prompts.filter(function (p) {
            return p.is_favorite === 1;
        }).length;

        document.getElementById("statTotal").textContent = String(state.prompts.length);
        document.getElementById("statCategories").textContent = String(categories.length);
        document.getElementById("statFavorites").textContent = String(favCount);

        renderFilterChips(categories);

        let filtered = state.prompts.slice();
        if (state.showFav) {
            filtered = filtered.filter(function (p) {
                return p.is_favorite === 1;
            });
        } else if (state.selectedCat) {
            filtered = filtered.filter(function (p) {
                return p.category === state.selectedCat;
            });
        }

        if (state.q) {
            const query = state.q.toLowerCase();
            filtered = filtered.filter(function (p) {
                return (
                    p.prompt_text.toLowerCase().includes(query) ||
                    p.category.toLowerCase().includes(query)
                );
            });
        }

        filtered.sort(function (a, b) {
            if (state.sort === "newest") {
                return b.timestamp.localeCompare(a.timestamp) || b.id - a.id;
            }
            return a.timestamp.localeCompare(b.timestamp) || a.id - b.id;
        });

        if (filtered.length === 0) {
            galleryGrid.hidden = true;
            emptyState.hidden = false;
            if (state.q) {
                const strong = document.createElement("strong");
                strong.setAttribute("dir", "auto");
                strong.textContent = state.q;
                emptyStateText.replaceChildren(
                    document.createTextNode('No results matching query "'),
                    strong,
                    document.createTextNode('".')
                );
            } else if (state.selectedCat) {
                const strong = document.createElement("strong");
                strong.setAttribute("dir", "auto");
                strong.textContent = state.selectedCat;
                emptyStateText.replaceChildren(
                    document.createTextNode('No prompts found in category "'),
                    strong,
                    document.createTextNode('" yet.')
                );
            } else if (state.showFav) {
                emptyStateText.textContent = "You have not favorited any prompts yet.";
            } else {
                emptyStateText.textContent =
                    "Your prompt vault is empty. Start archiving your prompts in this browser demo.";
            }
            resetFiltersBtn.hidden = !(state.q || state.selectedCat || state.showFav);
            return;
        }

        emptyState.hidden = true;
        galleryGrid.hidden = false;
        const gridFragment = document.createDocumentFragment();
        filtered.forEach(function (item) {
            gridFragment.appendChild(createCardElement(item));
        });
        galleryGrid.replaceChildren(gridFragment);
    }

    function openDetailsModal(id, triggerEl) {
        const item = state.prompts.find(function (p) {
            return p.id === id;
        });
        if (!item || !modalController) return;

        modalImage.src = safeImageSrc(item.image_path);
        modalImage.alt = "Artwork for prompt: " + item.prompt_text.slice(0, 60);
        modalCategory.textContent = item.category;
        modalPromptText.textContent = item.prompt_text;
        modalDateText.textContent = "Added on " + String(item.timestamp || "").slice(0, 10);
        modalCharCountText.textContent = item.prompt_text.length + " chars";
        modalDownloadBtn.href = safeImageSrc(item.image_path);
        modalDownloadBtn.setAttribute("download", buildDownloadFilename(item));

        state.currentModalText = item.prompt_text;
        modalController.open(triggerEl);
    }

    function validatePromptAndCategory(prompt, rawCategory) {
        const category = normalizeAndValidateCategory(rawCategory);
        if (!prompt || !category) {
            showFlash("Please fill in all fields.", "error");
            return null;
        }
        if (!isValidCategory(category)) {
            showFlash(CATEGORY_ERROR_MSG, "error");
            return null;
        }
        return category;
    }

    function bindCharCounter(textareaId, counterId) {
        const input = document.getElementById(textareaId);
        const counter = document.getElementById(counterId);
        if (input && counter) {
            input.addEventListener("input", function () {
                counter.textContent = input.value.length + " chars";
            });
        }
    }

    function processUploadedFile(file) {
        if (!file) return;
        if (!ALLOWED_TYPES.includes(file.type)) {
            resetUploadSelection(
                "Invalid file type. Please select an image (png, jpg, jpeg, gif, webp)."
            );
            return;
        }
        if (file.size > MAX_FILE_BYTES) {
            resetUploadSelection("File too large. The image must not exceed 10 MB.");
            return;
        }

        const reader = new FileReader();
        reader.onload = function (event) {
            const dataUrl = String(event.target.result || "");
            if (!isSafeImageDataUrl(dataUrl)) {
                resetUploadSelection("Unsupported image data.");
                return;
            }
            const img = new Image();
            img.onload = function () {
                if (img.width * img.height > MAX_IMAGE_PIXELS) {
                    resetUploadSelection("Image dimensions exceed 20 million pixels.");
                    return;
                }
                pendingUploadDataUrl = dataUrl;
                fileLabel.textContent = file.name + " (" + (file.size / 1024).toFixed(1) + " KB)";
                preview.src = dataUrl;
                preview.hidden = false;
            };
            img.onerror = function () {
                resetUploadSelection("Please select a valid image file.");
            };
            img.src = dataUrl;
        };
        reader.readAsDataURL(file);
    }

    document.addEventListener("DOMContentLoaded", function () {
        loadPrompts();
        renderGallery();

        document.querySelectorAll("[data-nav]").forEach(function (el) {
            el.addEventListener("click", function (event) {
                event.preventDefault();
                navigateTo(el.dataset.nav);
            });
        });

        document.getElementById("searchForm").addEventListener("submit", function (event) {
            event.preventDefault();
        });

        searchInput.addEventListener("input", function () {
            state.q = searchInput.value.trim();
            searchClearBtn.hidden = !state.q;
            renderGallery();
        });

        searchClearBtn.addEventListener("click", function (event) {
            event.preventDefault();
            state.q = "";
            searchInput.value = "";
            searchClearBtn.hidden = true;
            renderGallery();
        });

        resetFiltersBtn.addEventListener("click", function () {
            state.q = "";
            state.selectedCat = "";
            state.showFav = false;
            searchInput.value = "";
            searchClearBtn.hidden = true;
            renderGallery();
        });

        sortNewest.addEventListener("click", function (event) {
            event.preventDefault();
            state.sort = "newest";
            sortNewest.classList.add("active");
            sortNewest.setAttribute("aria-current", "true");
            sortOldest.classList.remove("active");
            sortOldest.removeAttribute("aria-current");
            renderGallery();
        });

        sortOldest.addEventListener("click", function (event) {
            event.preventDefault();
            state.sort = "oldest";
            sortOldest.classList.add("active");
            sortOldest.setAttribute("aria-current", "true");
            sortNewest.classList.remove("active");
            sortNewest.removeAttribute("aria-current");
            renderGallery();
        });

        filterGroup.addEventListener("click", function (event) {
            const link = event.target.closest("a[data-filter-type]");
            if (!link) return;
            event.preventDefault();
            if (link.dataset.filterType === "all") {
                state.selectedCat = "";
                state.showFav = false;
            } else if (link.dataset.filterType === "favorites") {
                state.showFav = true;
                state.selectedCat = "";
            } else if (link.dataset.filterType === "category") {
                state.selectedCat = link.dataset.category || "";
                state.showFav = false;
            }
            renderGallery();
        });

        galleryGrid.addEventListener("click", function (event) {
            const btn = event.target.closest("[data-action]");
            if (!btn) return;
            const id = Number.parseInt(btn.dataset.id, 10);
            if (Number.isNaN(id)) return;

            const action = btn.dataset.action;
            if (action === "details") {
                openDetailsModal(id, btn);
            } else if (action === "copy") {
                const item = state.prompts.find(function (p) {
                    return p.id === id;
                });
                if (item && window.PromptVault) {
                    window.PromptVault.copyPrompt(item.prompt_text, btn);
                }
            } else if (action === "edit") {
                navigateTo("edit", id);
            } else if (action === "favorite") {
                const favItem = state.prompts.find(function (p) {
                    return p.id === id;
                });
                if (favItem) {
                    favItem.is_favorite = favItem.is_favorite ? 0 : 1;
                    savePrompts();
                    renderGallery();
                }
            } else if (action === "delete") {
                if (
                    window.confirm("Are you sure you want to delete this prompt and its artwork?")
                ) {
                    state.prompts = state.prompts.filter(function (p) {
                        return p.id !== id;
                    });
                    savePrompts();
                    renderGallery();
                    showFlash("Deleted successfully.", "success");
                }
            }
        });

        modalCopyBtn.addEventListener("click", function () {
            if (window.PromptVault) {
                window.PromptVault.copyPrompt(state.currentModalText, modalCopyBtn);
            }
        });

        document.querySelectorAll(".tag-pill[data-category]").forEach(function (pill) {
            pill.addEventListener("click", function () {
                document.getElementById("category").value = pill.dataset.category || "";
            });
        });

        bindCharCounter("prompt_text", "addCharCounter");
        bindCharCounter("edit_prompt_text", "editCharCounter");

        document.getElementById("addPromptForm").addEventListener("submit", function (event) {
            event.preventDefault();
            const prompt = document.getElementById("prompt_text").value.trim();
            const cat = validatePromptAndCategory(
                prompt,
                document.getElementById("category").value
            );
            if (!cat) return;
            if (!isSafeImageDataUrl(pendingUploadDataUrl)) {
                showFlash("Please select a valid image file.", "error");
                return;
            }

            const now = new Date().toISOString().replace("T", " ").slice(0, 19);
            const nextId =
                state.prompts.reduce(function (max, p) {
                    return Math.max(max, p.id);
                }, 0) + 1;

            state.prompts.unshift({
                id: nextId,
                image_path: pendingUploadDataUrl,
                prompt_text: prompt,
                category: cat,
                is_favorite: 0,
                timestamp: now,
            });
            savePrompts();
            navigateTo("gallery");
            showFlash("Prompt added successfully.", "success");
        });

        document.getElementById("editPromptForm").addEventListener("submit", function (event) {
            event.preventDefault();
            const id = Number.parseInt(document.getElementById("editItemId").value, 10);
            const newPrompt = document.getElementById("edit_prompt_text").value.trim();
            const newCat = validatePromptAndCategory(
                newPrompt,
                document.getElementById("edit_category").value
            );
            if (!newCat) return;

            const item = state.prompts.find(function (p) {
                return p.id === id;
            });
            if (item) {
                item.prompt_text = newPrompt;
                item.category = newCat;
                savePrompts();
                navigateTo("gallery");
                showFlash("Updated successfully.", "success");
            }
        });

        fileInput.addEventListener("change", function () {
            if (fileInput.files && fileInput.files.length) {
                processUploadedFile(fileInput.files[0]);
            }
        });

        ["dragenter", "dragover"].forEach(function (evt) {
            dropArea.addEventListener(evt, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropArea.classList.add("dragover");
            });
        });

        ["dragleave", "drop"].forEach(function (evt) {
            dropArea.addEventListener(evt, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropArea.classList.remove("dragover");
            });
        });

        dropArea.addEventListener("drop", function (event) {
            const files = event.dataTransfer ? event.dataTransfer.files : null;
            if (files && files.length) {
                processUploadedFile(files[0]);
            }
        });
    });
})();


const files = document.querySelector('#files');
const previews = document.querySelector('#previews');
const err = document.querySelector('#file-error');
const send = document.querySelector('#send');

let selectedFiles = [];
let urls = [];
let generation = 0;
let ready = false;
let submitting = false;

const isImage = f => /\.(jpe?g|png|webp)$/i.test(f.name);
const isVideo = f => /\.(mp4|mov|webm)$/i.test(f.name);

function syncFiles() {
    const dt = new DataTransfer();

    selectedFiles.forEach(file => dt.items.add(file));

    files.files = dt.files;
}

async function renderFiles(message = '') {
    const gen = ++generation;

    ready = false;
    send.disabled = true;

    previews.replaceChildren();
    urls.forEach(url => URL.revokeObjectURL(url));
    urls = [];

    err.textContent = message;

    const checks = [];

    selectedFiles.forEach((file, index) => {
        const image = isImage(file);
        const url = URL.createObjectURL(file);

        urls.push(url);

        const media = document.createElement(
            image ? 'img' : 'video'
        );

        if (!image) {
            media.controls = true;
            media.preload = 'metadata';
            media.playsInline = true;

            checks.push(new Promise(resolve => {
                let done = false;

                const finish = () => {
                    if (done) return;
                    done = true;

                    resolve(
                        Number.isFinite(media.duration)
                        && media.duration > 60.05
                    );
                };

                media.onloadedmetadata = finish;
                media.onerror = finish;
                setTimeout(finish, 3000);
            }));
        } else {
            media.alt = file.name;
        }

        media.src = url;

        const figure = document.createElement('figure');
        const caption = document.createElement('figcaption');

        caption.textContent = file.name;

        const remove = document.createElement('button');

        remove.type = 'button';
        remove.className = 'btn';
        remove.textContent = '✕ Entfernen';

        remove.addEventListener('click', () => {
            if (submitting) return;

            selectedFiles.splice(index, 1);

            syncFiles();
            renderFiles();
        });

        figure.append(media, caption, remove);
        previews.append(figure);
    });

    const results = await Promise.all(checks);

    if (gen !== generation) return;

    if (results.some(Boolean)) {
        err.textContent =
            'Videos dürfen maximal 60 Sekunden lang sein. Bitte entferne das zu lange Video.';
        return;
    }

    ready = selectedFiles.length > 0;

    send.disabled =
        !ready || submitting || send.dataset.locked === '1';
}

if (files) {
    files.addEventListener('change', () => {
        if (submitting) return;

        const incoming = Array.from(files.files);
        const messages = [];

        for (const file of incoming) {
            const image = isImage(file);
            const video = isVideo(file);

            if (!image && !video) {
                messages.push('Nicht unterstütztes Format.');
                continue;
            }

            const duplicate = selectedFiles.some(existing =>
                existing.name === file.name &&
                existing.size === file.size &&
                existing.lastModified === file.lastModified
            );

            if (duplicate) continue;

            const images = selectedFiles.filter(isImage).length;
            const videos = selectedFiles.filter(isVideo).length;

            if ((image && images >= 5) ||
                (video && videos >= 2)) {
                messages.push('Maximal 5 Fotos und 2 Videos.');
                continue;
            }

            if (file.size === 0) {
                messages.push('Eine Datei ist leer.');
                continue;
            }

            if (file.size > (image ? 10 : 50) * 1000 * 1000) {
                messages.push('Eine Datei ist zu groß.');
                continue;
            }

            selectedFiles.push(file);
        }

        syncFiles();

        renderFiles([...new Set(messages)].join(' '));
    });

    renderFiles();

    document.querySelector('#submit-form')
        .addEventListener('submit', e => {
            if (!ready || submitting ||
                send.dataset.locked === '1') {
                e.preventDefault();
                return;
            }

            submitting = true;
            send.disabled = true;
            send.textContent = 'Wird hochgeladen …';

            document.querySelector('#upload-status').textContent =
                'Bitte dieses Fenster geöffnet lassen, bis die Bestätigung erscheint.';
        });
}

for (const f of document.querySelectorAll('form[data-confirm]')) {
    f.addEventListener('submit', e => {
        if (!confirm(f.dataset.confirm)) {
            e.preventDefault();
        }
    });
}

const fullscreen = document.querySelector('#fullscreen');

if (fullscreen) {
    fullscreen.addEventListener('click', () => {
        if (document.fullscreenElement) {
            document.exitFullscreen();
        } else {
            document.documentElement.requestFullscreen().catch(() => {});
        }
    });

    document.querySelector('#hide-controls')
        ?.addEventListener('click', () => {
            document.body.classList.toggle('controls-hidden');
        });

    document.addEventListener('keydown', e => {
        if (e.target.matches('video,input,textarea,button')) return;

        const map = {
            ArrowLeft: 'prev-media',
            ArrowRight: 'next-media',
            ArrowUp: 'prev-setup',
            ArrowDown: 'next-setup'
        };

        if (map[e.key]) {
            e.preventDefault();
            document.getElementById(map[e.key])?.click();
        }

        if (e.key.toLowerCase() === 'h') {
            document.body.classList.toggle('controls-hidden');
        }

        if (e.key.toLowerCase() === 'f') {
            fullscreen.click();
        }
    });
}

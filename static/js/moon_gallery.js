(function () {
    const pendingSaves = new Map();

    window.onMoonGallerySaveResult = (requestId, succeeded, message) => {
        const complete = pendingSaves.get(requestId);
        if (!complete) return;
        pendingSaves.delete(requestId);
        clearTimeout(complete.timeout);
        if (succeeded) complete.resolve({ native: true, message });
        else complete.reject(new Error(message || 'Could not save to your phone gallery.'));
    };

    window.saveMediaToPhoneGallery = async (mediaUrl, fileName) => {
        const response = await fetch(new URL(mediaUrl, window.location.origin), {
            credentials: 'same-origin'
        });
        if (!response.ok) throw new Error('Could not download this media.');

        const mediaBlob = await response.blob();
        if (!mediaBlob.size) throw new Error('The media file is empty.');
        if (mediaBlob.size > 80 * 1024 * 1024) {
            throw new Error('Media is larger than the 80 MB gallery-save limit.');
        }
        if (!/^(image|video|audio)\//.test(mediaBlob.type)) {
            throw new Error('This media format cannot be saved to your phone gallery.');
        }

        if (!window.MoonGallery) {
            const objectUrl = URL.createObjectURL(mediaBlob);
            const downloadLink = document.createElement('a');
            downloadLink.href = objectUrl;
            downloadLink.download = fileName || 'moon-media';
            document.body.appendChild(downloadLink);
            downloadLink.click();
            downloadLink.remove();
            window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
            return { native: false, message: 'Download started. Open it from your phone Downloads.' };
        }

        const dataUrl = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.onerror = () => reject(new Error('Could not prepare the media for your gallery.'));
            reader.readAsDataURL(mediaBlob);
        });
        const requestId = `gallery-${Date.now()}-${Math.random().toString(36).slice(2)}`;
        const data = String(dataUrl).split(',')[1];
        const mimeType = mediaBlob.type || 'application/octet-stream';

        return new Promise((resolve, reject) => {
            const timeout = window.setTimeout(() => {
                pendingSaves.delete(requestId);
                reject(new Error('Saving to phone gallery timed out.'));
            }, 120000);
            pendingSaves.set(requestId, { resolve, reject, timeout });
            window.MoonGallery.postMessage(JSON.stringify({
                requestId,
                data,
                mimeType,
                fileName: fileName || 'moon-media'
            }));
        });
    };
})();

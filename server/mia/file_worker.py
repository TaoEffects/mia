"""Untrusted incoming file parser, invoked only as a disposable subprocess."""
import io
import json
import resource
import sys

MEMORY = 512 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_PIXELS = 50_000_000  # photos of 48 Mpx (iPhone Air: 24 Mpx = 24.47 M, refused at 24 M on 05/11)


def process(content, mime):
    from .files import check, DOCUMENT_CHARS, PHOTOS
    profile = mime.startswith("profile:")
    mime = mime.removeprefix("profile:")
    check(content, mime)
    if mime in PHOTOS:
        if profile:
            import base64
            from PIL import Image, ImageOps
            with Image.open(io.BytesIO(content)) as img:
                # Shrink before orientation/conversion: several full-size copies of a 48 Mpx photo
                # would exceed the worker's memory limit for a final avatar of only 256 px.
                img.thumbnail((512, 512))
                img = ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"), (256, 256))
                # Save only pixels: discard EXIF, ICC and all original metadata.
                clean = Image.new("RGB", img.size)
                clean.paste(img)
                out = io.BytesIO()
                clean.save(out, "JPEG", quality=85)
            return {"photo": base64.b64encode(out.getvalue()).decode()}
        return {}  # check() already decoded every pixel, inside this isolated process
    if mime == 'application/pdf':
        from pypdf import PdfReader
        from pypdf import overwrite_configuration
        overwrite_configuration(zlib_maximum_output_length=MAX_TEXT, lzw_maximum_output_length=MAX_TEXT,
                                run_length_maximum_output_length=MAX_TEXT, brotli_maximum_output_length=MAX_TEXT,
                                stream_decoding_work_maximum_length=MAX_TEXT * 4)
        text, decompressed = '', 0
        try:
            for page in PdfReader(io.BytesIO(content)).pages:
                content_stream = page.get_contents()
                if content_stream is not None:
                    decompressed += len(content_stream.get_data())
                    if decompressed > MAX_TEXT * 4:
                        raise ValueError('decompressed content too large')
                part = (page.extract_text() or '').strip()
                if len(text) + len(part) + 2 > MAX_TEXT:
                    raise ValueError('decompressed text too large')
                text += ('\n\n' if text else '') + part
        except ValueError:
            raise
        except Exception as exc:
            from pypdf.errors import LimitReachedError
            if isinstance(exc, (LimitReachedError, MemoryError)):
                raise ValueError('decompressed PDF too large') from exc
            text = ''  # nominal behaviour for unreadable PDFs, including scans
    else:
        text = content.decode('utf-8')
        if len(text) > MAX_TEXT:
            raise ValueError('text too large')
    return {'text': text[:DOCUMENT_CHARS], 'total': len(text)}


def main():
    if sys.platform == 'darwin':
        # macOS has no usable address-space rlimit. Sample this disposable process's own RSS.
        import os
        import signal
        def memory_check(*_):
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > MEMORY:
                os._exit(2)
        signal.signal(signal.SIGALRM, memory_check)
        signal.setitimer(signal.ITIMER_REAL, 0.02, 0.02)
    resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
    if sys.platform != "darwin":  # Darwin rejects these rlimits; its sampled RSS guard is above
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
        resource.setrlimit(resource.RLIMIT_DATA, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4 * 1024 * 1024, 4 * 1024 * 1024))
    try:
        result = process(sys.stdin.buffer.read(20 * 1024 * 1024 + 1), sys.argv[1])
        print(json.dumps(result))
    except Exception as exc:
        code = "too_many_pixels" if str(exc) == "too_many_pixels" else "file_processing_limit" if isinstance(exc, MemoryError) or "too large" in str(exc) else "file_invalid"
        print(json.dumps({"error": code}))
        sys.exit(2)
    finally:
        if sys.platform == "darwin":
            signal.setitimer(signal.ITIMER_REAL, 0)


if __name__ == '__main__':
    main()

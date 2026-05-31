import { app } from "../../../scripts/app.js";

function readJpegExifUserComment(arrayBuffer) {
	const view = new DataView(arrayBuffer);
	let offset = 0;
	if (view.getUint16(offset) !== 0xFFD8) return null;
	offset += 2;

	while (offset < view.byteLength - 1) {
		const marker = view.getUint16(offset);
		offset += 2;
		if ((marker & 0xFF00) !== 0xFF00) return null;

		if (marker === 0xFFE1) {
			const segmentLength = view.getUint16(offset);
			const exifStart = offset + 2;
			offset += segmentLength;

			if (exifStart + 4 > view.byteLength) continue;
			const exifSig = view.getUint32(exifStart);
			if (exifSig !== 0x45786966) continue;
			const tiffOffset = exifStart + 6;
			return parseTiffForUserComment(view, tiffOffset);
		} else if ((marker >= 0xFFD0 && marker <= 0xFFD7) || marker === 0xFFD8 || marker === 0xFFD9) {
			continue;
		} else if (marker === 0xFFDA) {
			break;
		} else {
			const segLen = view.getUint16(offset);
			offset += segLen;
		}
	}
	return null;
}

function parseTiffForUserComment(view, tiffOffset) {
	if (tiffOffset + 8 > view.byteLength) return null;
	const byteOrder = view.getUint16(tiffOffset);
	const littleEndian = byteOrder === 0x4949;
	const marker42 = view.getUint16(tiffOffset + 2, littleEndian);
	if (marker42 !== 0x002A) return null;

	const ifdOffset = view.getUint32(tiffOffset + 4, littleEndian);
	const ifdStart = tiffOffset + ifdOffset;
	if (ifdStart + 2 > view.byteLength) return null;

	const userComment = searchIfdForUserComment(view, tiffOffset, ifdStart, littleEndian);
	if (userComment !== null) return userComment;

	const exifIfdOffset = findExifIfd(view, tiffOffset, ifdStart, littleEndian);
	if (exifIfdOffset === null) return null;

	const exifIfdStart = tiffOffset + exifIfdOffset;
	return searchIfdForUserComment(view, tiffOffset, exifIfdStart, littleEndian);
}

function findExifIfd(view, tiffOffset, ifdStart, littleEndian) {
	const tagCount = view.getUint16(ifdStart, littleEndian);
	for (let i = 0; i < tagCount; i++) {
		const tagEntry = ifdStart + 2 + i * 12;
		if (tagEntry + 12 > view.byteLength) break;
		if (view.getUint16(tagEntry, littleEndian) === 0x8769) {
			return view.getUint32(tagEntry + 8, littleEndian);
		}
	}
	return null;
}

function searchIfdForUserComment(view, tiffOffset, ifdStart, littleEndian) {
	if (ifdStart + 2 > view.byteLength) return null;
	const tagCount = view.getUint16(ifdStart, littleEndian);

	for (let i = 0; i < tagCount; i++) {
		const tagEntry = ifdStart + 2 + i * 12;
		if (tagEntry + 12 > view.byteLength) break;
		if (view.getUint16(tagEntry, littleEndian) !== 0x9286) continue;

		const count = view.getUint32(tagEntry + 4, littleEndian);
		const valueOffset = view.getUint32(tagEntry + 8, littleEndian);

		const dataStart = count <= 4 ? tagEntry + 8 : tiffOffset + valueOffset;
		if (dataStart + count > view.byteLength) return null;

		const rawBytes = new Uint8Array(view.buffer, dataStart, count);

		if (count > 8) {
			const prefix = String.fromCharCode(...rawBytes.slice(0, 8));
			if (prefix === "ASCII\x00\x00\x00") {
				return new TextDecoder("ascii").decode(rawBytes.slice(8)).replace(/\0+$/, "");
			}
			if (prefix === "UNICODE\x00") {
				return new TextDecoder("utf-16be").decode(
					new Uint8Array(rawBytes.buffer, rawBytes.byteOffset + 8, rawBytes.length - 8)
				).replace(/\0+$/, "");
			}
		}

		const decoded = new TextDecoder("utf-8").decode(rawBytes);
		return decoded.replace(/\0+$/, "");
	}
	return null;
}

function isJpegFile(file) {
	return (
		file.type === "image/jpeg" ||
		file.name?.toLowerCase().endsWith(".jpg") ||
		file.name?.toLowerCase().endsWith(".jpeg")
	);
}

app.registerExtension({
	name: "comfyui-jpg-workflow.dragDrop",
	async setup() {
		const handleFile = app.handleFile;
		app.handleFile = async function (file) {
			if (isJpegFile(file)) {
				try {
					const buffer = await file.arrayBuffer();
					const userComment = readJpegExifUserComment(buffer);
					if (userComment) {
						const parsed = typeof userComment === "string" ? JSON.parse(userComment) : userComment;
						if (parsed.workflow) {
							await this.loadGraphData(parsed.workflow);
							return;
						}
						if (parsed.prompt) {
							this.loadApiJson(parsed.prompt);
							return;
						}
					}
				} catch (e) {
					console.warn("[comfyui-jpg-workflow] Failed to read JPG EXIF:", e);
				}
			}
			return handleFile.apply(this, arguments);
		};
	},
});
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

/// In the browser build: hand the PDF to the browser as a download.
Future<bool> openPdfBytes(List<int> bytes, String fileName) async {
  final blob = web.Blob([Uint8List.fromList(bytes).toJS].toJS, web.BlobPropertyBag(type: 'application/pdf'));
  final url = web.URL.createObjectURL(blob);
  final anchor = web.HTMLAnchorElement()
    ..href = url
    ..download = fileName;
  web.document.body?.append(anchor);
  anchor.click();
  anchor.remove();
  web.URL.revokeObjectURL(url);
  return true;
}

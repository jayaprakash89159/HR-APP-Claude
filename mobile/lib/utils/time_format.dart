import 'package:intl/intl.dart';

/// Formats a clock/break time from the API for display, e.g. "12:47 PM".
///
/// The API sends ISO-8601 timestamps with an offset (e.g.
/// "2026-11-26T12:47:49+05:30" or "...T07:17:49+00:00"). DateTime.parse turns
/// these into UTC, so they must be converted with toLocal() before formatting;
/// formatting the UTC value showed 12:47 PM IST as "07:17".
/// Plain "HH:mm[:ss]" strings are shown as-is in 12-hour form.
String formatApiTime(dynamic value, {String empty = '--:--'}) {
  final raw = value?.toString().trim() ?? '';
  if (raw.isEmpty) return empty;

  final parsed = DateTime.tryParse(raw);
  if (parsed != null) return DateFormat('hh:mm a').format(parsed.toLocal());

  final timeOnly = RegExp(r'^(\d{1,2}):(\d{2})').firstMatch(raw);
  if (timeOnly != null) {
    final t = DateTime(2000, 1, 1, int.parse(timeOnly.group(1)!), int.parse(timeOnly.group(2)!));
    return DateFormat('hh:mm a').format(t);
  }
  return raw;
}

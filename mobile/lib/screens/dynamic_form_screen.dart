import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import '../services/api_service.dart';
import '../utils/app_theme.dart';
import 'spine_screens.dart';

const _brand = Color(0xFF0B4F8A);
const _titleStyle = TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w700);

/// Any form the server describes at /api/v1/m/form/<kind>/ (fields, choices,
/// initial values, recent requests). Validation messages come back per field.
class DynamicFormScreen extends StatefulWidget {
  final String kind;
  final String? pk;
  const DynamicFormScreen({super.key, required this.kind, this.pk});

  @override
  State<DynamicFormScreen> createState() => _DynamicFormScreenState();
}

class _DynamicFormScreenState extends State<DynamicFormScreen> {
  Map<String, dynamic>? _meta;
  List<Map<String, dynamic>> _fields = [];
  final Map<String, dynamic> _values = {};
  final Map<String, TextEditingController> _ctrls = {};
  final Map<String, (String, List<int>)> _files = {};
  Map<String, List<String>> _errors = {};
  String? _loadError;
  bool _busy = false;

  String get _path => '/api/v1/m/form/${widget.kind}/${widget.pk != null ? '?pk=${widget.pk}' : ''}';

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    for (final c in _ctrls.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _load() async {
    final r = await context.read<ApiService>().get(_path);
    if (!mounted) return;
    if (!r.success) {
      setState(() => _loadError = r.error);
      return;
    }
    final data = Map<String, dynamic>.from(r.data as Map);
    setState(() {
      _meta = data;
      _fields = (data['fields'] as List).map((f) => Map<String, dynamic>.from(f)).toList();
      for (final f in _fields) {
        final name = f['name'] as String;
        _values[name] = f['initial'];
        if (['text', 'textarea', 'email', 'url', 'number', 'password'].contains(f['type'])) {
          _ctrls[name] = TextEditingController(text: f['initial']?.toString() ?? '');
        }
      }
    });
  }

  Future<void> _submit({bool delete = false}) async {
    if (delete) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Remove'),
          content: const Text('Remove this entry?'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
            ElevatedButton(style: ElevatedButton.styleFrom(backgroundColor: AppTheme.danger),
                onPressed: () => Navigator.pop(ctx, true), child: const Text('Remove')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() {
      _busy = true;
      _errors = {};
    });
    final api = context.read<ApiService>();
    final body = <String, dynamic>{};
    if (delete) {
      body['_delete'] = true;
    } else {
      for (final f in _fields) {
        final name = f['name'] as String;
        if (f['type'] == 'file') continue;
        body[name] = _ctrls.containsKey(name) ? _ctrls[name]!.text : _values[name];
      }
    }
    final ApiResponse r;
    if (_files.isNotEmpty && !delete) {
      final fields = <String, String>{};
      body.forEach((k, v) {
        if (v == null) return;
        fields[k] = v is bool ? (v ? 'true' : 'false') : v.toString();
      });
      r = await api.postFiles(_path, fields, _files);
    } else {
      r = await api.post(_path, body);
    }
    if (!mounted) return;
    setState(() => _busy = false);
    if (r.success) {
      showSnack(context, (r.data is Map ? r.data['message'] : null) ?? 'Saved.');
      Navigator.of(context).pop(true);
      return;
    }
    if (r.data is Map && r.data['errors'] is Map) {
      setState(() {
        _errors = (r.data['errors'] as Map).map((k, v) => MapEntry(k.toString(), (v as List).map((e) => e.toString()).toList()));
      });
    } else {
      showSnack(context, r.error ?? 'Could not save.', ok: false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final meta = _meta;
    return Scaffold(
      appBar: AppBar(title: Text(meta?['title'] ?? ''), backgroundColor: _brand, foregroundColor: Colors.white, titleTextStyle: _titleStyle),
      body: meta == null
          ? Center(child: _loadError != null ? Padding(padding: const EdgeInsets.all(24), child: Text(_loadError!, textAlign: TextAlign.center)) : const CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.fromLTRB(16, 16, 16, 40), children: [
              if ((meta['intro'] ?? '').toString().isNotEmpty)
                Padding(padding: const EdgeInsets.only(bottom: 8), child: Text(meta['intro'], style: const TextStyle(color: AppTheme.textSecondary))),
              if ((meta['note'] ?? '').toString().isNotEmpty)
                Container(
                  margin: const EdgeInsets.only(bottom: 10),
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(color: const Color(0xFFE0F2FE), borderRadius: BorderRadius.circular(8)),
                  child: Text(meta['note'], style: const TextStyle(color: _brand, fontSize: 13)),
                ),
              if (meta['locked'] == true)
                const Padding(padding: EdgeInsets.only(bottom: 10),
                    child: Text('HR has approved this; it can no longer be changed.', style: TextStyle(color: AppTheme.danger))),
              if (_errors['__all__'] != null)
                Padding(padding: const EdgeInsets.only(bottom: 10),
                    child: Text(_errors['__all__']!.join('\n'), style: const TextStyle(color: AppTheme.danger))),
              for (final f in _fields) Padding(padding: const EdgeInsets.only(bottom: 14), child: _field(f)),
              const SizedBox(height: 4),
              SizedBox(
                height: 50,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(backgroundColor: _brand),
                  onPressed: _busy || meta['locked'] == true ? null : () => _submit(),
                  child: _busy ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                      : Text(meta['submit_label'] ?? 'Save'),
                ),
              ),
              if (meta['can_delete'] == true)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: TextButton.icon(
                    onPressed: _busy ? null : () => _submit(delete: true),
                    icon: const Icon(Icons.delete_outline_rounded, color: AppTheme.danger),
                    label: const Text('Remove', style: TextStyle(color: AppTheme.danger)),
                  ),
                ),
              if ((meta['history'] as List? ?? []).isNotEmpty) ...[
                const SizedBox(height: 24),
                const Text('Recent requests', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                const SizedBox(height: 8),
                for (final h in meta['history'] as List)
                  ItemCard(item: Map<String, dynamic>.from(h), reload: () async {
                    await _load();
                  }),
              ],
            ]),
    );
  }

  Widget _field(Map<String, dynamic> f) {
    final name = f['name'] as String;
    final label = '${f['label']}${f['required'] == true ? ' *' : ''}';
    final error = _errors[name]?.join('\n');
    final help = (f['help'] ?? '').toString();
    switch (f['type']) {
      case 'checkbox':
        return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(f['label'] ?? ''),
            subtitle: help.isEmpty ? null : Text(help),
            value: _values[name] == true,
            onChanged: (v) => setState(() => _values[name] = v),
          ),
          if (error != null) Text(error, style: const TextStyle(color: AppTheme.danger, fontSize: 12)),
        ]);
      case 'select':
        final choices = (f['choices'] as List).map((c) => Map<String, dynamic>.from(c)).toList();
        final current = choices.any((c) => c['value'] == _values[name]?.toString()) ? _values[name]?.toString() : null;
        return DropdownButtonFormField<String>(
          value: current,
          isExpanded: true,
          decoration: InputDecoration(labelText: label, errorText: error, helperText: help.isEmpty ? null : help, helperMaxLines: 3),
          items: [for (final c in choices) DropdownMenuItem(value: c['value'] as String, child: Text(c['label'] ?? '', overflow: TextOverflow.ellipsis))],
          onChanged: (v) => setState(() => _values[name] = v),
        );
      case 'date':
      case 'time':
        final isDate = f['type'] == 'date';
        final v = _values[name]?.toString();
        String shown = 'Choose';
        if (v != null && v.isNotEmpty) {
          if (isDate) {
            final d = DateTime.tryParse(v);
            shown = d == null ? v : DateFormat('dd MMM yyyy').format(d);
          } else {
            shown = v.substring(0, v.length >= 5 ? 5 : v.length);
          }
        }
        return InkWell(
          onTap: () async {
            if (isDate) {
              final init = DateTime.tryParse(v ?? '') ?? DateTime.now();
              final d = await showDatePicker(context: context, initialDate: init, firstDate: DateTime(1950), lastDate: DateTime(2100));
              if (d != null) setState(() => _values[name] = DateFormat('yyyy-MM-dd').format(d));
            } else {
              final parts = (v ?? '09:00').split(':');
              final t = await showTimePicker(context: context,
                  initialTime: TimeOfDay(hour: int.tryParse(parts[0]) ?? 9, minute: int.tryParse(parts.length > 1 ? parts[1] : '0') ?? 0));
              if (t != null) setState(() => _values[name] = '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}');
            }
          },
          child: InputDecorator(
            decoration: InputDecoration(labelText: label, errorText: error, helperText: help.isEmpty ? null : help,
                suffixIcon: Icon(isDate ? Icons.calendar_today_rounded : Icons.schedule_rounded, size: 18)),
            child: Text(shown),
          ),
        );
      case 'file':
        final picked = _files[name];
        return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13)),
          const SizedBox(height: 6),
          OutlinedButton.icon(
            onPressed: () async {
              final res = await FilePicker.platform.pickFiles(withData: true, type: FileType.custom,
                  allowedExtensions: ['pdf', 'jpg', 'jpeg', 'png']);
              final file = res?.files.single;
              if (file?.bytes != null) setState(() => _files[name] = (file!.name, file.bytes!));
            },
            icon: const Icon(Icons.attach_file_rounded),
            label: Text(picked == null ? 'Choose file (PDF / photo)' : picked.$1, overflow: TextOverflow.ellipsis),
          ),
          if (help.isNotEmpty) Text(help, style: const TextStyle(fontSize: 12, color: AppTheme.textMuted)),
          if (error != null) Text(error, style: const TextStyle(color: AppTheme.danger, fontSize: 12)),
        ]);
      default:
        final type = f['type'];
        return TextField(
          controller: _ctrls[name],
          obscureText: type == 'password',
          maxLines: type == 'textarea' ? 3 : 1,
          keyboardType: type == 'number'
              ? const TextInputType.numberWithOptions(decimal: true, signed: true)
              : type == 'email' ? TextInputType.emailAddress : type == 'url' ? TextInputType.url : TextInputType.text,
          decoration: InputDecoration(labelText: label, errorText: error, errorMaxLines: 3,
              helperText: help.isEmpty ? null : help, helperMaxLines: 3, alignLabelWithHint: type == 'textarea'),
        );
    }
  }
}

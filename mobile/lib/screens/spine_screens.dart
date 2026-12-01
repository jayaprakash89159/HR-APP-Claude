import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/api_service.dart';
import '../services/auth_service.dart';
import '../utils/app_theme.dart';
import '../utils/pdf_opener_stub.dart'
    if (dart.library.io) '../utils/pdf_opener_io.dart'
    if (dart.library.js_interop) '../utils/pdf_opener_web.dart';
import '../widgets/spine_tiles.dart';

const _brand = Color(0xFF0B4F8A);
const _titleStyle = TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w700);

void showSnack(BuildContext context, String msg, {bool ok = true}) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(
    content: Text(msg),
    backgroundColor: ok ? AppTheme.secondary : AppTheme.danger,
    behavior: SnackBarBehavior.floating,
  ));
}

/// Loads one JSON document from the server and rebuilds when refreshed.
class ServerView extends StatefulWidget {
  final String path;
  final Widget Function(BuildContext context, Map<String, dynamic> data, Future<void> Function() reload) builder;
  const ServerView({super.key, required this.path, required this.builder});

  @override
  State<ServerView> createState() => _ServerViewState();
}

class _ServerViewState extends State<ServerView> {
  Map<String, dynamic>? _data;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = _data == null);
    final r = await context.read<ApiService>().get(widget.path);
    if (!mounted) return;
    if (r.statusCode == 401) {
      await context.read<AuthService>().logout();
      return;
    }
    setState(() {
      _loading = false;
      if (r.success && r.data is Map) {
        _data = Map<String, dynamic>.from(r.data as Map);
        _error = null;
      } else {
        _error = r.error ?? 'Could not load.';
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Center(child: CircularProgressIndicator());
    if (_data == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.info_outline_rounded, size: 48, color: AppTheme.textMuted),
            const SizedBox(height: 12),
            Text(_error ?? 'Could not load.', textAlign: TextAlign.center),
            const SizedBox(height: 12),
            OutlinedButton(onPressed: _load, child: const Text('Try again')),
          ]),
        ),
      );
    }
    return RefreshIndicator(onRefresh: _load, child: widget.builder(context, _data!, _load));
  }
}

// ── Home ─────────────────────────────────────────────────────────────────────

class SpineHomeScreen extends StatelessWidget {
  const SpineHomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF1F3F6),
      appBar: AppBar(
        backgroundColor: _brand,
        foregroundColor: Colors.white,
        title: const Text('WorkSphere', style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700)),
        actions: [
          IconButton(icon: const Icon(Icons.fact_check_rounded), tooltip: 'Approvals', onPressed: () => openRoute(context, 'screen:approvals')),
        ],
      ),
      body: ServerView(
        path: '/api/v1/m/home/',
        builder: (context, data, reload) {
          final profile = Map<String, dynamic>.from(data['profile'] ?? {});
          final today = data['today'] == null ? null : Map<String, dynamic>.from(data['today']);
          final sections = (data['sections'] as List? ?? []).map((s) => Map<String, dynamic>.from(s)).toList();
          return ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 24), children: [
            _ProfileHeader(profile: profile, today: today),
            if (data['notice'] != null)
              Container(
                margin: const EdgeInsets.only(bottom: 12),
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(color: const Color(0xFFFFF7ED), borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: const Color(0xFFFDBA74))),
                child: Text(data['notice'], style: const TextStyle(color: Color(0xFF9A3412))),
              ),
            for (final s in sections)
              SectionCard(
                title: s['title'] ?? '',
                child: TileGrid(
                  tiles: s['tiles'] as List,
                  aspect: s['style'] == 'app' ? 0.88 : 0.95,
                  builder: (t) => s['style'] == 'app'
                      ? AppTile(tile: t, onTap: () async {
                          await openRoute(context, t['route']);
                          reload();
                        })
                      : ViewTile(tile: t, onTap: () async {
                          await openRoute(context, t['route']);
                          reload();
                        }),
                ),
              ),
          ]);
        },
      ),
    );
  }
}

class _ProfileHeader extends StatelessWidget {
  final Map<String, dynamic> profile;
  final Map<String, dynamic>? today;
  const _ProfileHeader({required this.profile, this.today});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        gradient: const LinearGradient(colors: [Color(0xFF0B4F8A), Color(0xFF1479C4)]),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          CircleAvatar(radius: 24, backgroundColor: Colors.white24,
              child: Text(profile['initials'] ?? 'U', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: 18))),
          const SizedBox(width: 12),
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(profile['name'] ?? '', style: const TextStyle(color: Colors.white, fontSize: 17, fontWeight: FontWeight.w700)),
            Text([profile['code'], profile['designation']].where((x) => x != null && x.toString().isNotEmpty).join(' · '),
                style: const TextStyle(color: Colors.white70, fontSize: 12.5)),
          ])),
        ]),
        if (today != null) ...[
          const SizedBox(height: 12),
          Row(children: [
            _chip(Icons.login_rounded, 'In ${today!['clock_in']}'),
            const SizedBox(width: 8),
            _chip(Icons.logout_rounded, 'Out ${today!['clock_out']}'),
            const SizedBox(width: 8),
            Expanded(child: Text(today!['status'] ?? '', textAlign: TextAlign.right, maxLines: 2,
                style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w600))),
          ]),
        ],
      ]),
    );
  }

  Widget _chip(IconData icon, String text) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(color: Colors.white12, borderRadius: BorderRadius.circular(20)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(icon, size: 13, color: Colors.white70),
          const SizedBox(width: 4),
          Text(text, style: const TextStyle(color: Colors.white, fontSize: 12)),
        ]),
      );
}

// ── Self Service / Quick Info grids ──────────────────────────────────────────

class GridScreen extends StatelessWidget {
  final String gridKey;
  const GridScreen({super.key, required this.gridKey});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF1F3F6),
      appBar: AppBar(backgroundColor: _brand, foregroundColor: Colors.white, titleTextStyle: _titleStyle),
      body: ServerView(
        path: '/api/v1/m/grid/$gridKey/',
        builder: (context, data, reload) => ListView(padding: const EdgeInsets.all(12), children: [
          SectionCard(
            title: data['title'] ?? '',
            centered: true,
            child: TileGrid(
              tiles: data['tiles'] as List,
              aspect: 0.82,
              spacing: 8,
              builder: (t) => IconTile(tile: t, onTap: () => openRoute(context, t['route'])),
            ),
          ),
        ]),
      ),
    );
  }
}

// ── Read-only pages made of blocks ───────────────────────────────────────────

class InfoPageScreen extends StatelessWidget {
  final String pageKey;
  const InfoPageScreen({super.key, required this.pageKey});

  @override
  Widget build(BuildContext context) {
    return ServerView(
      path: '/api/v1/m/page/$pageKey/',
      builder: (context, data, reload) {
        final actions = (data['actions'] as List? ?? []).map((a) => Map<String, dynamic>.from(a)).toList();
        return Scaffold(
          appBar: AppBar(title: Text(data['title'] ?? ''), backgroundColor: _brand, foregroundColor: Colors.white, titleTextStyle: _titleStyle),
          body: RefreshIndicator(
            onRefresh: reload,
            child: ListView(padding: const EdgeInsets.fromLTRB(14, 14, 14, 100), children: [
              if ((data['note'] ?? '').toString().isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 12),
                  child: Text(data['note'], style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13)),
                ),
              for (final b in (data['blocks'] as List? ?? [])) BlockView(block: Map<String, dynamic>.from(b), reload: reload),
              if (actions.isNotEmpty) ...[
                const SizedBox(height: 8),
                Wrap(spacing: 10, runSpacing: 10, children: [
                  for (final a in actions) ActionButton(action: a, reload: reload),
                ]),
              ],
            ]),
          ),
        );
      },
    );
  }
}

class ActionButton extends StatelessWidget {
  final Map<String, dynamic> action;
  final Future<void> Function() reload;
  const ActionButton({super.key, required this.action, required this.reload});

  @override
  Widget build(BuildContext context) {
    return ElevatedButton.icon(
      style: ElevatedButton.styleFrom(backgroundColor: _brand, padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12)),
      icon: Icon(tileIcon(action['icon']), size: 18),
      label: Text(action['label'] ?? ''),
      onPressed: () => runAction(context, action, reload),
    );
  }
}

/// Runs an action from the server: open a route, download a file, or post.
Future<void> runAction(BuildContext context, Map<String, dynamic> action, Future<void> Function() reload) async {
  final api = context.read<ApiService>();
  if (action['route'] != null) {
    await openRoute(context, action['route']);
    await reload();
    return;
  }
  if (action['download'] != null) {
    final bytes = await api.getBytes(action['download']);
    if (!context.mounted) return;
    if (bytes == null) {
      showSnack(context, 'Download failed.', ok: false);
      return;
    }
    final opened = await openPdfBytes(bytes, action['filename'] ?? 'document.pdf');
    if (context.mounted && !opened) showSnack(context, 'Saved, but no app could open the file.', ok: false);
    return;
  }
  if (action['post'] != null) {
    String? reason;
    final needsReason = action['needs_reason'] == true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final ctrl = TextEditingController();
        return AlertDialog(
          title: Text(action['label'] ?? 'Confirm'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(action['confirm'] ?? 'Are you sure?'),
            if (needsReason) ...[
              const SizedBox(height: 12),
              TextField(controller: ctrl, maxLines: 2, decoration: const InputDecoration(labelText: 'Reason'),
                  onChanged: (v) => reason = v),
            ],
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
            ElevatedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Yes')),
          ],
        );
      },
    );
    if (ok != true) return;
    final body = Map<String, dynamic>.from(action['body'] ?? {});
    if (reason != null) body['reason'] = reason;
    final r = await api.post(action['post'], body);
    if (!context.mounted) return;
    showSnack(context, r.success ? (r.data['message'] ?? 'Done.') : (r.error ?? 'Failed.'), ok: r.success);
    await reload();
  }
}

class BlockView extends StatelessWidget {
  final Map<String, dynamic> block;
  final Future<void> Function() reload;
  const BlockView({super.key, required this.block, required this.reload});

  @override
  Widget build(BuildContext context) {
    final title = block['title'];
    Widget body;
    switch (block['type']) {
      case 'fields':
        final rows = (block['rows'] as List).map((r) => Map<String, dynamic>.from(r)).toList();
        body = Card(
          margin: EdgeInsets.zero,
          child: Column(children: [
            for (var i = 0; i < rows.length; i++) ...[
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Expanded(flex: 4, child: Text(rows[i]['label'] ?? '', style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13))),
                  const SizedBox(width: 10),
                  Expanded(flex: 6, child: Text(rows[i]['value'] ?? '', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13.5))),
                ]),
              ),
              if (i < rows.length - 1) const Divider(height: 1),
            ],
          ]),
        );
        break;
      case 'items':
        final items = (block['items'] as List).map((r) => Map<String, dynamic>.from(r)).toList();
        body = items.isEmpty
            ? Card(margin: EdgeInsets.zero, child: Padding(padding: const EdgeInsets.all(18),
                child: Text(block['empty'] ?? 'Nothing here yet.', style: const TextStyle(color: AppTheme.textSecondary))))
            : Column(children: [for (final it in items) ItemCard(item: it, reload: reload)]);
        break;
      case 'idcard':
        body = _IdCard(block: block);
        break;
      default:
        body = const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (title != null && title.toString().isNotEmpty)
          Padding(padding: const EdgeInsets.only(bottom: 8, left: 2),
              child: Text(title, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700))),
        body,
      ]),
    );
  }
}

Color statusColor(String s) {
  final v = s.toLowerCase();
  if (v.contains('reject') || v.contains('absent') || v.contains('expired') || v.contains('cancel')) return AppTheme.danger;
  if (v.contains('pending') || v.contains('await') || v.contains('waiting') || v.contains('requested') || v.contains('decide')) return AppTheme.accent;
  if (v.contains('half')) return const Color(0xFF8B5CF6);
  if (v.contains('approv') || v.contains('present') || v.contains('verified') || v.contains('salary') || v.contains('with you') || v.contains('late')) return AppTheme.secondary;
  return AppTheme.textSecondary;
}

class ItemCard extends StatelessWidget {
  final Map<String, dynamic> item;
  final Future<void> Function() reload;
  const ItemCard({super.key, required this.item, required this.reload});

  @override
  Widget build(BuildContext context) {
    final status = item['status']?.toString();
    final actions = (item['actions'] as List? ?? []).map((a) => Map<String, dynamic>.from(a)).toList();
    final lines = (item['lines'] as List? ?? []).map((x) => x.toString()).where((x) => x.isNotEmpty).toList();
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: item['route'] == null ? null : () async {
          await openRoute(context, item['route']);
          await reload();
        },
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Expanded(child: Text(item['title'] ?? '', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14.5))),
              if (status != null)
                Container(
                  margin: const EdgeInsets.only(left: 8),
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(color: statusColor(status).withOpacity(0.12), borderRadius: BorderRadius.circular(20)),
                  child: Text(status, style: TextStyle(color: statusColor(status), fontSize: 11, fontWeight: FontWeight.w700)),
                ),
              if (item['route'] != null) const Icon(Icons.chevron_right_rounded, color: AppTheme.textMuted),
            ]),
            if ((item['subtitle'] ?? '').toString().isNotEmpty)
              Padding(padding: const EdgeInsets.only(top: 3),
                  child: Text(item['subtitle'], style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13))),
            for (final l in lines)
              Padding(padding: const EdgeInsets.only(top: 3), child: Text(l, style: const TextStyle(fontSize: 12.5))),
            if (actions.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Wrap(spacing: 8, children: [
                  for (final a in actions)
                    OutlinedButton(
                      style: OutlinedButton.styleFrom(
                          foregroundColor: a['style'] == 'danger' ? AppTheme.danger : _brand,
                          side: BorderSide(color: a['style'] == 'danger' ? AppTheme.danger : _brand),
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6)),
                      onPressed: () => runAction(context, a, reload),
                      child: Text(a['label'] ?? ''),
                    ),
                ]),
              ),
          ]),
        ),
      ),
    );
  }
}

class _IdCard extends StatelessWidget {
  final Map<String, dynamic> block;
  const _IdCard({required this.block});

  @override
  Widget build(BuildContext context) {
    final rows = (block['rows'] as List? ?? []).map((r) => Map<String, dynamic>.from(r)).toList();
    final name = (block['name'] ?? '').toString();
    final initials = name.split(' ').where((p) => p.isNotEmpty).take(2).map((p) => p[0]).join().toUpperCase();
    return Container(
      decoration: BoxDecoration(borderRadius: BorderRadius.circular(16), color: Colors.white,
          boxShadow: [BoxShadow(color: Colors.black.withOpacity(0.12), blurRadius: 16, offset: const Offset(0, 6))]),
      clipBehavior: Clip.antiAlias,
      child: Column(children: [
        Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(vertical: 22),
          decoration: const BoxDecoration(gradient: LinearGradient(colors: [Color(0xFF0B4F8A), Color(0xFF1479C4)])),
          child: Column(children: [
            const Text('WORKSPHERE', style: TextStyle(color: Colors.white70, letterSpacing: 4, fontSize: 12, fontWeight: FontWeight.w700)),
            const SizedBox(height: 14),
            CircleAvatar(radius: 42, backgroundColor: Colors.white,
                child: Text(initials, style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800, color: _brand))),
            const SizedBox(height: 12),
            Text(name, style: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.w800)),
            Text(block['designation'] ?? '', style: const TextStyle(color: Colors.white70)),
          ]),
        ),
        Padding(
          padding: const EdgeInsets.all(18),
          child: Column(children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
              decoration: BoxDecoration(color: const Color(0xFFE0F2FE), borderRadius: BorderRadius.circular(20)),
              child: Text(block['code'] ?? '', style: const TextStyle(fontWeight: FontWeight.w800, color: _brand, letterSpacing: 1.5)),
            ),
            const SizedBox(height: 6),
            Text(block['department'] ?? '', style: const TextStyle(color: AppTheme.textSecondary)),
            const SizedBox(height: 12),
            for (final r in rows)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Row(children: [
                  SizedBox(width: 100, child: Text(r['label'] ?? '', style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13))),
                  Expanded(child: Text(r['value'] ?? '', style: const TextStyle(color: AppTheme.textPrimary, fontWeight: FontWeight.w600, fontSize: 13))),
                ]),
              ),
          ]),
        ),
      ]),
    );
  }
}

// ── Approvals ────────────────────────────────────────────────────────────────

class ApprovalsScreen extends StatefulWidget {
  const ApprovalsScreen({super.key});

  @override
  State<ApprovalsScreen> createState() => _ApprovalsScreenState();
}

class _ApprovalsScreenState extends State<ApprovalsScreen> {
  String _group = 'All';

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Approvals'), backgroundColor: _brand, foregroundColor: Colors.white, titleTextStyle: _titleStyle),
      body: ServerView(
        path: '/api/v1/m/approvals/',
        builder: (context, data, reload) {
          final items = (data['items'] as List).map((i) => Map<String, dynamic>.from(i)).toList();
          final counts = Map<String, dynamic>.from(data['counts'] ?? {});
          final shown = _group == 'All' ? items : items.where((i) => i['group'] == _group).toList();
          return ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 40), children: [
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(children: [
                for (final g in ['All', ...counts.keys])
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      label: Text(g == 'All' ? 'All (${items.length})' : '$g (${counts[g]})'),
                      selected: _group == g,
                      onSelected: (_) => setState(() => _group = g),
                    ),
                  ),
              ]),
            ),
            const SizedBox(height: 10),
            if (shown.isEmpty)
              const Padding(
                padding: EdgeInsets.all(40),
                child: Column(children: [
                  Icon(Icons.task_alt_rounded, size: 56, color: AppTheme.secondary),
                  SizedBox(height: 10),
                  Text('Nothing is waiting for your approval.', textAlign: TextAlign.center),
                ]),
              ),
            for (final i in shown) _ApprovalCard(item: i, reload: reload),
          ]);
        },
      ),
    );
  }
}

class _ApprovalCard extends StatelessWidget {
  final Map<String, dynamic> item;
  final Future<void> Function() reload;
  const _ApprovalCard({required this.item, required this.reload});

  Future<void> _decide(BuildContext context, String decision) async {
    final remarks = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(decision == 'approved' ? 'Approve' : 'Reject'),
        content: TextField(controller: remarks, maxLines: 2,
            decoration: InputDecoration(labelText: decision == 'approved' ? 'Remarks (optional)' : 'Reason')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Back')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: decision == 'approved' ? AppTheme.secondary : AppTheme.danger),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(decision == 'approved' ? 'Approve' : 'Reject'),
          ),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    final api = context.read<ApiService>();
    final d = Map<String, dynamic>.from(item['decide']);
    final body = <String, dynamic>{...Map<String, dynamic>.from(d['extra'] ?? {}), d['field']: decision, 'remarks': remarks.text};
    final r = d['method'] == 'PATCH' ? await api.patch(d['url'], body) : await api.post(d['url'], body);
    if (!context.mounted) return;
    final msg = r.success
        ? ((r.data is Map && r.data['message'] != null) ? r.data['message'] : (decision == 'approved' ? 'Approved.' : 'Rejected.'))
        : (r.error ?? 'Failed.');
    showSnack(context, msg, ok: r.success);
    await reload();
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            CircleAvatar(radius: 18, backgroundColor: _brand.withOpacity(0.1),
                child: Text((item['name'] ?? '?').toString().substring(0, 1), style: const TextStyle(color: _brand, fontWeight: FontWeight.w800))),
            const SizedBox(width: 10),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(item['name'] ?? '', style: const TextStyle(fontWeight: FontWeight.w700)),
              Text('${item['code'] ?? ''} · ${item['stage'] ?? ''}', style: const TextStyle(color: AppTheme.textSecondary, fontSize: 12)),
            ])),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              decoration: BoxDecoration(color: const Color(0xFFFEF3C7), borderRadius: BorderRadius.circular(20)),
              child: Text(item['group'] ?? '', style: const TextStyle(fontSize: 11, color: Color(0xFF92400E), fontWeight: FontWeight.w700)),
            ),
          ]),
          const SizedBox(height: 10),
          Text(item['title'] ?? '', style: const TextStyle(fontWeight: FontWeight.w600)),
          if ((item['detail'] ?? '').toString().isNotEmpty) Text(item['detail'], style: const TextStyle(fontSize: 13)),
          if ((item['note'] ?? '').toString().isNotEmpty)
            Padding(padding: const EdgeInsets.only(top: 4),
                child: Text(item['note'], style: const TextStyle(fontSize: 12.5, color: AppTheme.textSecondary, fontStyle: FontStyle.italic))),
          const SizedBox(height: 10),
          Row(children: [
            Expanded(child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(foregroundColor: AppTheme.danger, side: const BorderSide(color: AppTheme.danger)),
              onPressed: () => _decide(context, 'rejected'),
              icon: const Icon(Icons.close_rounded, size: 18), label: const Text('Reject'))),
            const SizedBox(width: 10),
            Expanded(child: ElevatedButton.icon(
              style: ElevatedButton.styleFrom(backgroundColor: AppTheme.secondary, padding: const EdgeInsets.symmetric(vertical: 12)),
              onPressed: () => _decide(context, 'approved'),
              icon: const Icon(Icons.check_rounded, size: 18), label: const Text('Approve'))),
          ]),
        ]),
      ),
    );
  }
}

// ── Settings ─────────────────────────────────────────────────────────────────

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final auth = context.watch<AuthService>();
    final user = auth.currentUser ?? {};
    return Scaffold(
      appBar: AppBar(title: const Text('Settings'), backgroundColor: _brand, foregroundColor: Colors.white, titleTextStyle: _titleStyle),
      body: ListView(padding: const EdgeInsets.all(14), children: [
        Card(child: Column(children: [
          ListTile(leading: const Icon(Icons.person_rounded), title: Text('${user['first_name'] ?? ''} ${user['last_name'] ?? ''}'.trim().isEmpty ? (user['email'] ?? '') : '${user['first_name'] ?? ''} ${user['last_name'] ?? ''}'),
              subtitle: Text(user['email'] ?? '')),
          const Divider(height: 1),
          ListTile(leading: const Icon(Icons.badge_rounded), title: const Text('Role'), trailing: Text((user['role'] ?? '').toString().replaceAll('_', ' '))),
        ])),
        const SizedBox(height: 10),
        Card(child: Column(children: [
          ListTile(leading: const Icon(Icons.lock_reset_rounded), title: const Text('Change password'),
              trailing: const Icon(Icons.chevron_right_rounded), onTap: () => openRoute(context, 'form:password')),
          const Divider(height: 1),
          ListTile(leading: const Icon(Icons.fact_check_rounded), title: const Text('My approvers'),
              trailing: const Icon(Icons.chevron_right_rounded), onTap: () => openRoute(context, 'page:approvers')),
          const Divider(height: 1),
          ListTile(leading: const Icon(Icons.inbox_rounded), title: const Text('My requests'),
              trailing: const Icon(Icons.chevron_right_rounded), onTap: () => openRoute(context, 'page:my_requests')),
        ])),
        const SizedBox(height: 10),
        Card(child: ListTile(leading: const Icon(Icons.dns_rounded), title: const Text('Server'),
            subtitle: Text(ApiService.baseUrl.isEmpty ? 'This site' : ApiService.baseUrl))),
      ]),
    );
  }
}

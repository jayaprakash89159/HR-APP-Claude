import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';

/// Icons the server refers to by name (apps/employees/mobile_api.py).
const Map<String, IconData> kTileIcons = {
  'beach': Icons.beach_access_rounded,
  'beach_cancel': Icons.event_busy_rounded,
  'walk': Icons.directions_walk_rounded,
  'org': Icons.account_tree_rounded,
  'swipe': Icons.credit_card_rounded,
  'timer': Icons.timelapse_rounded,
  'shift': Icons.swap_horiz_rounded,
  'clock': Icons.fingerprint_rounded,
  'overtime': Icons.more_time_rounded,
  'receipt': Icons.receipt_long_rounded,
  'person': Icons.directions_walk_rounded,
  'team': Icons.groups_rounded,
  'calendar': Icons.event_available_rounded,
  'info': Icons.contact_page_rounded,
  'approval': Icons.fact_check_rounded,
  'requests': Icons.inbox_rounded,
  'payslip': Icons.request_quote_rounded,
  'people': Icons.groups_rounded,
  'contact': Icons.contact_phone_rounded,
  'person_edit': Icons.manage_accounts_rounded,
  'statutory': Icons.newspaper_rounded,
  'bank': Icons.account_balance_rounded,
  'family': Icons.child_care_rounded,
  'nominee': Icons.people_alt_rounded,
  'passport': Icons.public_rounded,
  'license': Icons.badge_rounded,
  'skills': Icons.view_in_ar_rounded,
  'language': Icons.translate_rounded,
  'school': Icons.school_rounded,
  'social': Icons.contacts_rounded,
  'assets': Icons.lan_rounded,
  'work': Icons.work_history_rounded,
  'phone': Icons.phone_in_talk_rounded,
  'shield': Icons.shield_rounded,
  'download': Icons.file_download_rounded,
  'tax': Icons.insert_photo_rounded,
  'tax_edit': Icons.edit_document,
  'leave_balance': Icons.work_history_rounded,
  'sync': Icons.sync_rounded,
  'holiday': Icons.assignment_rounded,
  'document': Icons.description_rounded,
  'approver': Icons.person_pin_rounded,
  'add': Icons.add_rounded,
  'edit': Icons.edit_rounded,
  'upload': Icons.upload_file_rounded,
};

IconData tileIcon(String? name) => kTileIcons[name] ?? Icons.apps_rounded;

Color hexColor(String? hex, [Color fallback = const Color(0xFF0891B2)]) {
  if (hex == null || hex.length != 7) return fallback;
  return Color(int.parse('FF${hex.substring(1)}', radix: 16));
}

/// Opens a server route: page:<key>, form:<kind>[:<pk>], grid:<key>, screen:<name>.
Future<void> openRoute(BuildContext context, String? route) async {
  if (route == null || route.isEmpty) return;
  final i = route.indexOf(':');
  final kind = route.substring(0, i);
  final rest = route.substring(i + 1);
  switch (kind) {
    case 'page':
      await context.push('/page/$rest');
      break;
    case 'grid':
      await context.push('/grid/$rest');
      break;
    case 'form':
      final parts = rest.split(':');
      await context.push(parts.length > 1 ? '/form/${parts[0]}?pk=${parts[1]}' : '/form/${parts[0]}');
      break;
    case 'screen':
      await context.push('/${rest == 'attendance' ? 'attendance' : rest}');
      break;
  }
}

/// "Applications" tile: coloured picture on top, darker label band below.
class AppTile extends StatelessWidget {
  final Map<String, dynamic> tile;
  final VoidCallback onTap;
  const AppTile({super.key, required this.tile, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final color = hexColor(tile['color']);
    return _Badge(
      count: tile['badge'],
      child: Material(
        color: color.withOpacity(0.75),
        borderRadius: BorderRadius.circular(8),
        clipBehavior: Clip.antiAlias,
        elevation: 1,
        child: InkWell(
          onTap: onTap,
          child: Column(children: [
            Expanded(child: Center(child: Icon(tileIcon(tile['icon']), color: Colors.white, size: 40))),
            Container(
              width: double.infinity,
              color: Color.lerp(color, Colors.black, 0.25),
              padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
              child: Text(tile['label'] ?? '', textAlign: TextAlign.center, maxLines: 2,
                  style: const TextStyle(color: Colors.white, fontSize: 13, fontWeight: FontWeight.w600)),
            ),
          ]),
        ),
      ),
    );
  }
}

/// "View" tile: label band on top, pale picture below.
class ViewTile extends StatelessWidget {
  final Map<String, dynamic> tile;
  final VoidCallback onTap;
  const ViewTile({super.key, required this.tile, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final color = hexColor(tile['color']);
    return _Badge(
      count: tile['badge'],
      child: Material(
        color: color.withOpacity(0.45),
        borderRadius: BorderRadius.circular(8),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          child: Column(children: [
            Container(
              width: double.infinity,
              color: color,
              padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
              child: Text(tile['label'] ?? '', textAlign: TextAlign.center, maxLines: 2,
                  style: const TextStyle(color: Colors.white, fontSize: 13, fontWeight: FontWeight.w600)),
            ),
            Expanded(child: Center(child: Icon(tileIcon(tile['icon']), color: Colors.white, size: 40))),
          ]),
        ),
      ),
    );
  }
}

/// Self Service / Quick Info tile: big coloured icon with a caption.
class IconTile extends StatelessWidget {
  final Map<String, dynamic> tile;
  final VoidCallback onTap;
  const IconTile({super.key, required this.tile, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(10),
      child: Padding(
        padding: const EdgeInsets.all(6),
        child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
          Icon(tileIcon(tile['icon']), size: 52, color: hexColor(tile['color'])),
          const SizedBox(height: 10),
          Text(tile['label'] ?? '', textAlign: TextAlign.center, maxLines: 2,
              style: TextStyle(fontSize: 13.5, color: Theme.of(context).colorScheme.onSurface.withOpacity(0.85))),
        ]),
      ),
    );
  }
}

class _Badge extends StatelessWidget {
  final dynamic count;
  final Widget child;
  const _Badge({required this.count, required this.child});

  @override
  Widget build(BuildContext context) {
    final n = count is int ? count as int : 0;
    if (n <= 0) return child;
    return Stack(clipBehavior: Clip.none, children: [
      Positioned.fill(child: child),
      Positioned(
        right: -6, top: -6,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
          decoration: BoxDecoration(color: const Color(0xFFDC2626), borderRadius: BorderRadius.circular(12),
              border: Border.all(color: Colors.white, width: 2)),
          child: Text(n > 99 ? '99+' : '$n', style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w800)),
        ),
      ),
    ]);
  }
}

/// A white card with a title bar, like Spine's "Applications" / "View" boxes.
class SectionCard extends StatelessWidget {
  final String title;
  final bool centered;
  final Widget child;
  const SectionCard({super.key, required this.title, required this.child, this.centered = false});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      decoration: BoxDecoration(
        color: scheme.surface,
        borderRadius: BorderRadius.circular(8),
        boxShadow: [BoxShadow(color: Colors.black.withOpacity(0.06), blurRadius: 6, offset: const Offset(0, 2))],
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(18, 16, 18, 14),
          child: Text(title, textAlign: centered ? TextAlign.center : TextAlign.start,
              style: TextStyle(fontSize: 24, fontWeight: FontWeight.w500, color: scheme.onSurface)),
        ),
        Divider(height: 1, color: scheme.onSurface.withOpacity(0.1)),
        Padding(padding: const EdgeInsets.all(16), child: child),
      ]),
    );
  }
}

/// Three-across grid used by every tile section.
class TileGrid extends StatelessWidget {
  final List tiles;
  final Widget Function(Map<String, dynamic> tile) builder;
  final double aspect;
  final double spacing;
  const TileGrid({super.key, required this.tiles, required this.builder, this.aspect = 0.92, this.spacing = 18});

  @override
  Widget build(BuildContext context) {
    return GridView.count(
      crossAxisCount: 3,
      shrinkWrap: true,
      physics: const NeverScrollableScrollPhysics(),
      mainAxisSpacing: spacing,
      crossAxisSpacing: spacing,
      childAspectRatio: aspect,
      children: [for (final t in tiles) builder(Map<String, dynamic>.from(t as Map))],
    );
  }
}

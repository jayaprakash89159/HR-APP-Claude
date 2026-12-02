import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import '../services/auth_service.dart';
import '../screens/home_screen.dart';
import '../screens/login_screen.dart';
import '../screens/leave_screen.dart';
import '../screens/profile_screen.dart';
import '../screens/payslip_screen.dart';
import '../screens/spine_screens.dart';
import '../screens/dynamic_form_screen.dart';
import '../widgets/main_shell.dart';

class AppRouter {
  static GoRouter router(AuthService auth) {
    return GoRouter(
      initialLocation: '/',
      redirect: (context, state) {
        final isLoggedIn = auth.isAuthenticated;
        final isLoginPage = state.matchedLocation == '/login';
        if (!isLoggedIn && !isLoginPage) return '/login';
        if (isLoggedIn && isLoginPage) return '/';
        return null;
      },
      refreshListenable: auth,
      routes: [
        GoRoute(path: '/login', builder: (_, __) => const LoginScreen()),
        ShellRoute(
          builder: (context, state, child) => MainShell(child: child),
          routes: [
            // Spine-style home: Applications + View tiles.
            GoRoute(path: '/', builder: (_, __) => const SpineHomeScreen()),
            // "Atten." — clock in / out with selfie and location.
            GoRoute(path: '/attendance', builder: (_, __) => const HomeScreen()),
            GoRoute(path: '/leave', builder: (_, __) => const LeaveScreen()),
            GoRoute(path: '/payslips', builder: (_, __) => const PayslipScreen()),
            GoRoute(path: '/profile', builder: (_, __) => const ProfileScreen()),
            GoRoute(path: '/approvals', builder: (_, __) => const ApprovalsScreen()),
            GoRoute(path: '/settings', builder: (_, __) => const SettingsScreen()),
            GoRoute(path: '/id-card', builder: (_, __) => const InfoPageScreen(key: ValueKey('id_card'), pageKey: 'id_card')),
            GoRoute(path: '/grid/:key', builder: (_, s) => GridScreen(key: ValueKey(s.pathParameters['key']), gridKey: s.pathParameters['key']!)),
            GoRoute(path: '/page/:key', builder: (_, s) => InfoPageScreen(key: ValueKey(s.pathParameters['key']), pageKey: s.pathParameters['key']!)),
            GoRoute(
              path: '/form/:kind',
              builder: (_, s) => DynamicFormScreen(
                key: ValueKey('${s.pathParameters['kind']}-${s.uri.queryParameters['pk']}'),
                kind: s.pathParameters['kind']!,
                pk: s.uri.queryParameters['pk'],
              ),
            ),
          ],
        ),
      ],
    );
  }
}

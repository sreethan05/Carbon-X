import 'package:carbonx_mobile/src/api_client.dart';
import 'package:carbonx_mobile/src/app.dart';
import 'package:carbonx_mobile/src/session_store.dart';
// ignore: deprecated_member_use
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('farmer can correct an invalid code and sign out',
      (tester) async {
    _setScreen(tester);
    final session = _MemorySession();
    final api = _FarmerApi(session);
    await tester.pumpWidget(CarbonXApp(api: api, session: session));

    await tester.enterText(find.byType(TextField), '9000000001');
    await tester.tap(find.text('Send OTP'));
    await tester.pumpAndSettle();
    expect(find.text('Change number'), findsOneWidget);
    expect(find.text('Resend code'), findsOneWidget);
    expect(tester.widget<TextField>(find.byType(TextField).first).readOnly,
        isTrue);

    final code = find.byType(TextField).last;
    await tester.enterText(code, '123');
    await tester.tap(find.text('Verify and sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Enter the six-digit code.'), findsOneWidget);
    expect(api.loginAttempts, 0);

    await tester.enterText(code, '123456');
    await tester.tap(find.text('Verify and sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Namaste, Test Farmer'), findsOneWidget);
    expect(find.text('Demo farms'), findsOneWidget);
    expect(api.loginAttempts, 1);
    expect(api.getCalls, ['/me']);

    await tester.tap(find.text('Market'));
    await tester.pumpAndSettle();
    expect(find.text('Sample listings · Database offline'), findsOneWidget);
    expect(find.text('No active listings right now.'), findsOneWidget);

    await tester.tap(find.text('Profile'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sign out'));
    await tester.pumpAndSettle();
    expect(find.text('Send OTP'), findsOneWidget);
    expect(session.isAuthenticated, isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Indian phone paste prefixes normalize before length limit',
      (tester) async {
    _setScreen(tester);
    final session = _MemorySession();
    await tester.pumpWidget(
      CarbonXApp(api: _FarmerApi(session), session: session),
    );
    final phoneField = find.byType(TextField).first;
    for (final value in [
      '+91 9876543210',
      '919876543210',
      '09876543210',
    ]) {
      await tester.enterText(phoneField, value);
      await tester.pump();
      expect(
        tester.widget<TextField>(phoneField).controller!.text,
        '9876543210',
      );
    }
  });

  test('session token uses vault, migrates legacy token and persists role',
      () async {
    SharedPreferences.setMockInitialValues({});
    final vault = _MemoryVault();
    final session = SessionStore(tokenVault: vault);
    await session.save(
      newToken: 'secure-token',
      user: {'name': 'Farmer', 'phone': '9000000001', 'role': 'farmer'},
    );
    expect(vault.value, 'secure-token');
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('carbonx_token'), isNull);
    expect(prefs.getString('carbonx_role'), 'farmer');

    final restored = SessionStore(tokenVault: vault);
    await restored.restore();
    expect(restored.token, 'secure-token');
    expect(restored.role, 'farmer');
    expect(restored.name, 'Farmer');

    await restored.clear();
    expect(restored.token, isNull);
    expect(restored.role, isNull);
    expect(restored.name, isNull);
    expect(vault.value, isNull);
    expect(prefs.getString('carbonx_role'), isNull);

    SharedPreferences.setMockInitialValues({'carbonx_token': 'legacy-token'});
    final migrationVault = _MemoryVault();
    final migrated = SessionStore(tokenVault: migrationVault);
    await migrated.restore();
    final migrationPrefs = await SharedPreferences.getInstance();
    expect(migrated.token, 'legacy-token');
    expect(migrationVault.value, 'legacy-token');
    expect(migrationPrefs.getString('carbonx_token'), isNull);
  });

  testWidgets('decimal strings render in dashboard, market and wallet',
      (tester) async {
    _setScreen(tester);
    final session = _MemorySession()
      ..setAuthenticated(role: 'farmer', name: 'Decimal Farmer');
    final api = _DecimalApi(session);
    await tester.pumpWidget(CarbonXApp(api: api, session: session));
    await tester.pumpAndSettle();
    expect(find.text('12.5'), findsOneWidget);
    expect(find.textContaining('12.5 estimated credits'), findsOneWidget);

    await tester.tap(find.text('Market'));
    await tester.pumpAndSettle();
    expect(find.text('₹12.50 per credit'), findsOneWidget);
    expect(find.text('12.5 estimated credits'), findsOneWidget);

    await tester.tap(find.text('Wallet'));
    await tester.pumpAndSettle();
    expect(find.text('₹45.67'), findsOneWidget);
    expect(find.text('₹8.25'), findsOneWidget);
  });

  testWidgets('non-farmer role sees workspace card without farmer API call',
      (tester) async {
    _setScreen(tester);
    final session = _MemorySession()
      ..setAuthenticated(role: 'corporate', name: 'Buyer');
    final api = _FarmerApi(session);
    await tester.pumpWidget(CarbonXApp(api: api, session: session));
    await tester.pumpAndSettle();
    expect(find.textContaining('corporate workspace'), findsOneWidget);
    expect(api.getCalls, isEmpty);
    await tester.tap(find.text('Wallet'));
    await tester.pumpAndSettle();
    expect(find.textContaining('view wallet data'), findsOneWidget);
    expect(api.getCalls, isEmpty);
  });
}

void _setScreen(WidgetTester tester) {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(360, 800);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
}

class _FarmerApi extends ApiClient {
  _FarmerApi(super.session);

  int loginAttempts = 0;
  final List<String> getCalls = [];
  static const _user = {
    'name': 'Test Farmer',
    'phone': '9000000001',
    'demo': true,
    'role': 'farmer',
  };

  @override
  Future<ApiResult> post(String path, [Map<String, dynamic>? body]) async {
    switch (path) {
      case '/login/send-otp':
        expect(body, {'phone': '9000000001'});
        return const ApiResult(success: true, data: {});
      case '/login':
        loginAttempts++;
        expect(body, {'phone': '9000000001', 'otp': '123456'});
        return const ApiResult(
          success: true,
          data: {'token': 'test-token', 'user': _user},
        );
      default:
        throw StateError('Unexpected POST $path');
    }
  }

  @override
  Future<ApiResult> get(String path) async {
    getCalls.add(path);
    if (path == '/me') {
      return const ApiResult(success: true, data: {'user': _user, 'farms': []});
    }
    if (path.startsWith('/marketplace/listings?')) {
      return const ApiResult(
        success: true,
        data: {'source': 'fallback', 'listings': []},
      );
    }
    return const ApiResult(success: true, data: {});
  }
}

class _DecimalApi extends _FarmerApi {
  _DecimalApi(super.session);

  @override
  Future<ApiResult> get(String path) async {
    if (path == '/me') {
      return const ApiResult(
        success: true,
        data: {
          'user': {'name': 'Decimal Farmer'},
          'farms': [
            {
              'name': 'Decimal farm',
              'crop_type': 'Rice',
              'area_hectares': 1,
              'total_credits': '12.50',
            }
          ],
        },
      );
    }
    if (path.startsWith('/marketplace/listings')) {
      return const ApiResult(
        success: true,
        data: {
          'listings': [
            {
              'crop': 'Rice',
              'price_per_credit': '12.50',
              'total_credits': '12.50',
            }
          ],
        },
      );
    }
    if (path == '/wallet') {
      return const ApiResult(
        success: true,
        data: {
          'farmer_share_total': '45.67',
          'transactions': [
            {'farmer_share': '8.25'}
          ],
        },
      );
    }
    return const ApiResult(success: true, data: {});
  }
}

class _MemorySession extends SessionStore {
  String? _activeToken;
  String? _name;
  String? _phone;
  String? _role;

  @override
  String? get token => _activeToken;
  @override
  String? get name => _name;
  @override
  String? get phone => _phone;
  @override
  String? get role => _role;

  void setAuthenticated({required String role, required String name}) {
    _activeToken = 'existing-token';
    _role = role;
    _name = name;
  }

  @override
  Future<void> save(
      {required String newToken, Map<String, dynamic>? user}) async {
    _activeToken = newToken;
    _name = user?['name'] as String?;
    _phone = user?['phone'] as String?;
    _role = user?['role'] as String?;
    notifyListeners();
  }

  @override
  Future<void> clear() async {
    _activeToken = null;
    _name = null;
    _phone = null;
    _role = null;
    notifyListeners();
  }
}

class _MemoryVault implements TokenVault {
  String? value;

  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String token) async {
    value = token;
  }
  @override
  Future<void> delete() async {
    value = null;
  }
}

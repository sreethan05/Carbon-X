import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

abstract interface class TokenVault {
  Future<String?> read();
  Future<void> write(String token);
  Future<void> delete();
}

class SecureTokenVault implements TokenVault {
  SecureTokenVault({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;
  static const _key = 'carbonx_token';

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String token) => _storage.write(key: _key, value: token);

  @override
  Future<void> delete() => _storage.delete(key: _key);
}

class SessionStore extends ChangeNotifier {
  SessionStore({TokenVault? tokenVault})
      : _tokenVault = tokenVault ?? SecureTokenVault();

  static const _tokenKey = 'carbonx_token';
  static const _fallbackTokenKey = 'carbonx_token_fallback';
  static const _nameKey = 'carbonx_name';
  static const _phoneKey = 'carbonx_phone';
  static const _roleKey = 'carbonx_role';

  final TokenVault _tokenVault;
  String? token;
  String? name;
  String? phone;
  String? role;
  bool get isAuthenticated => token?.isNotEmpty == true;

  Future<void> restore() async {
    final prefs = await SharedPreferences.getInstance();
    name = prefs.getString(_nameKey);
    phone = prefs.getString(_phoneKey);
    role = prefs.getString(_roleKey);
    try {
      token = await _tokenVault.read();
    } catch (_) {
      // Secure storage can be unavailable on desktop or test platforms.
      token = prefs.getString(_fallbackTokenKey);
    }
    if (token == null) {
      final fallbackToken = prefs.getString(_fallbackTokenKey);
      if (fallbackToken != null) {
        try {
          await _tokenVault.write(fallbackToken);
          await prefs.remove(_fallbackTokenKey);
        } catch (_) {
          // Continue with the compatibility token while secure storage is down.
        }
        token = fallbackToken;
      }
    }
    final legacyToken = prefs.getString(_tokenKey);
    if (legacyToken != null) {
      if (token == null) {
        try {
          await _tokenVault.write(legacyToken);
          token = legacyToken;
        } catch (_) {
          await prefs.setString(_fallbackTokenKey, legacyToken);
          token = legacyToken;
        }
      }
      await prefs.remove(_tokenKey);
    }
    notifyListeners();
  }

  Future<void> save(
      {required String newToken, Map<String, dynamic>? user}) async {
    final prefs = await SharedPreferences.getInstance();
    final newName = user?['name']?.toString();
    final newPhone = user?['phone']?.toString();
    final newRole = user?['role']?.toString();
    if (newName == null) {
      await prefs.remove(_nameKey);
    } else {
      await prefs.setString(_nameKey, newName);
    }
    if (newPhone == null) {
      await prefs.remove(_phoneKey);
    } else {
      await prefs.setString(_phoneKey, newPhone);
    }
    if (newRole == null || newRole.isEmpty) {
      await prefs.remove(_roleKey);
    } else {
      await prefs.setString(_roleKey, newRole);
    }
    try {
      await _tokenVault.write(newToken);
      await prefs.remove(_tokenKey);
      await prefs.remove(_fallbackTokenKey);
    } catch (_) {
      // SharedPreferences is a compatibility fallback for unsupported hosts.
      if (!await prefs.setString(_fallbackTokenKey, newToken)) {
        throw StateError('Session storage is unavailable.');
      }
      await prefs.remove(_tokenKey);
    }
    token = newToken;
    name = newName;
    phone = newPhone;
    role = newRole;
    notifyListeners();
  }

  Future<void> clear() async {
    token = null;
    name = null;
    phone = null;
    role = null;
    final prefs = await SharedPreferences.getInstance();
    try {
      await _tokenVault.delete();
    } catch (_) {
      // Continue clearing non-sensitive session data on unsupported hosts.
    }
    await prefs.remove(_tokenKey);
    await prefs.remove(_fallbackTokenKey);
    await prefs.remove(_nameKey);
    await prefs.remove(_phoneKey);
    await prefs.remove(_roleKey);
    notifyListeners();
  }
}

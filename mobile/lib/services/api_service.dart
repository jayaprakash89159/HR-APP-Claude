import 'dart:convert';
import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:cross_file/cross_file.dart';

class ApiService {
  static const String baseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: kIsWeb ? 'http://localhost:8000' : 'http://10.0.2.2:8000',
  );
  static const _storage = FlutterSecureStorage();

  // Token management.
  // On the web, flutter_secure_storage needs WebCrypto (crypto.subtle), which
  // browsers only expose on HTTPS or localhost; over plain http://<LAN-IP> every
  // write throws and login silently fails. Its web backend is localStorage
  // anyway, so use SharedPreferences (also localStorage) there. Native
  // Android/iOS builds keep the Keystore/Keychain-backed secure storage.
  static const _accessKey = 'access_token';
  static const _refreshKey = 'refresh_token';

  Future<String?> _read(String key) async {
    if (kIsWeb) return (await SharedPreferences.getInstance()).getString(key);
    return _storage.read(key: key);
  }

  Future<void> _write(String key, String value) async {
    if (kIsWeb) {
      await (await SharedPreferences.getInstance()).setString(key, value);
    } else {
      await _storage.write(key: key, value: value);
    }
  }

  Future<String?> getAccessToken() => _read(_accessKey);
  Future<String?> getRefreshToken() => _read(_refreshKey);

  Future<void> saveTokens(String access, String refresh) async {
    await _write(_accessKey, access);
    await _write(_refreshKey, refresh);
  }

  Future<void> clearTokens() async {
    if (kIsWeb) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_accessKey);
      await prefs.remove(_refreshKey);
    } else {
      await _storage.deleteAll();
    }
  }

  // Headers
  Future<Map<String, String>> _headers({bool withAuth = true}) async {
    final headers = {'Content-Type': 'application/json'};
    if (withAuth) {
      final token = await getAccessToken();
      if (token != null) headers['Authorization'] = 'Bearer $token';
    }
    return headers;
  }

  // Refresh token
  Future<bool> refreshToken() async {
    final refresh = await getRefreshToken();
    if (refresh == null) return false;

    try {
      final response = await http.post(
        Uri.parse('$baseUrl/api/v1/auth/token/refresh/'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'refresh': refresh}),
      );

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        await saveTokens(data['access'], data['refresh'] ?? refresh);
        return true;
      }
    } catch (_) {}
    return false;
  }

  // Generic GET
  Future<ApiResponse> get(String path) async {
    try {
      final response = await http.get(
        Uri.parse('$baseUrl$path'),
        headers: await _headers(),
      );
      return _handleResponse(response);
    } on SocketException {
      return ApiResponse(success: false, error: 'No internet connection');
    } catch (e) {
      return ApiResponse(success: false, error: e.toString());
    }
  }

  // Generic POST
  Future<ApiResponse> post(String path, Map<String, dynamic> body) async {
    try {
      final response = await http.post(
        Uri.parse('$baseUrl$path'),
        headers: await _headers(),
        body: jsonEncode(body),
      );
      return _handleResponse(response);
    } on SocketException {
      return ApiResponse(success: false, error: 'No internet connection');
    } catch (e) {
      return ApiResponse(success: false, error: e.toString());
    }
  }

  // Generic PATCH
  Future<ApiResponse> patch(String path, Map<String, dynamic> body) async {
    try {
      final response = await http.patch(
        Uri.parse('$baseUrl$path'),
        headers: await _headers(),
        body: jsonEncode(body),
      );
      return _handleResponse(response);
    } on SocketException {
      return ApiResponse(success: false, error: 'No internet connection');
    } catch (e) {
      return ApiResponse(success: false, error: e.toString());
    }
  }

  /// Multipart POST with any number of files ({field: (fileName, bytes)}).
  Future<ApiResponse> postFiles(String path, Map<String, String> fields,
      Map<String, (String, List<int>)> files) async {
    try {
      final token = await getAccessToken();
      final request = http.MultipartRequest('POST', Uri.parse('$baseUrl$path'));
      if (token != null) request.headers['Authorization'] = 'Bearer $token';
      request.fields.addAll(fields);
      files.forEach((field, file) {
        request.files.add(http.MultipartFile.fromBytes(field, file.$2, filename: file.$1));
      });
      final response = await http.Response.fromStream(await request.send());
      return _handleResponse(response);
    } on SocketException {
      return ApiResponse(success: false, error: 'No internet connection');
    } catch (e) {
      return ApiResponse(success: false, error: e.toString());
    }
  }

  /// Raw bytes (PDF downloads). Returns null on failure.
  Future<List<int>?> getBytes(String path) async {
    try {
      final response = await http.get(Uri.parse('$baseUrl$path'), headers: await _headers());
      if (response.statusCode == 200) return response.bodyBytes;
    } catch (_) {}
    return null;
  }

  // POST with multipart (files + form data)
  Future<ApiResponse> postMultipart(
    String path,
    Map<String, String> fields, {
    XFile? imageFile,
    String imageField = 'selfie',
  }) async {
    try {
      final token = await getAccessToken();
      final request = http.MultipartRequest('POST', Uri.parse('$baseUrl$path'));

      if (token != null) request.headers['Authorization'] = 'Bearer $token';
      request.fields.addAll(fields);

      if (imageFile != null) {
        // fromBytes works on web too (no filesystem paths in the browser).
        final bytes = await imageFile.readAsBytes();
        final name = imageFile.name.isNotEmpty ? imageFile.name : 'selfie.jpg';
        request.files.add(http.MultipartFile.fromBytes(imageField, bytes, filename: name));
      }

      final streamedResponse = await request.send();
      final response = await http.Response.fromStream(streamedResponse);
      return _handleResponse(response);
    } on SocketException {
      return ApiResponse(success: false, error: 'No internet connection');
    } catch (e) {
      return ApiResponse(success: false, error: e.toString());
    }
  }

  // Response handler with auto-refresh
  ApiResponse _handleResponse(http.Response response) {
    try {
      final data = jsonDecode(response.body);
      if (response.statusCode >= 200 && response.statusCode < 300) {
        return ApiResponse(success: true, data: data);
      } else if (response.statusCode == 400 && data is Map && data['errors'] is Map) {
        // Form validation errors from the mobile API: keep them per field.
        return ApiResponse(success: false, data: data, error: 'Please correct the highlighted fields.', statusCode: 400);
      } else if (response.statusCode == 400) {
        return ApiResponse(success: false, error: _extractError(data), statusCode: 400);
      } else if (response.statusCode == 401) {
        return ApiResponse(success: false, error: 'Session expired. Please login again.', statusCode: 401);
      } else if (response.statusCode == 403) {
        return ApiResponse(success: false, error: data is Map && data['error'] != null ? data['error'].toString() : 'Access denied.', statusCode: 403);
      } else if (response.statusCode == 404) {
        return ApiResponse(success: false, error: data is Map && data['error'] != null ? data['error'].toString() : 'Resource not found.', statusCode: 404);
      } else if (response.statusCode == 409) {
        return ApiResponse(success: false, error: _extractError(data), statusCode: 409);
      } else if (response.statusCode >= 500) {
        return ApiResponse(success: false, error: 'Server error. Please try again later.', statusCode: response.statusCode);
      }
      return ApiResponse(success: false, error: 'Unexpected error.', statusCode: response.statusCode);
    } catch (e) {
      return ApiResponse(success: false, error: 'Invalid server response');
    }
  }

  String _extractError(dynamic data) {
    if (data is Map) {
      if (data.containsKey('error')) return data['error'].toString();
      if (data.containsKey('detail')) return data['detail'].toString();
      // Field errors
      final errors = <String>[];
      data.forEach((key, value) {
        if (value is List) errors.add('$key: ${value.join(', ')}');
        else errors.add('$key: $value');
      });
      return errors.join('\n');
    }
    return data.toString();
  }
}

class ApiResponse {
  final bool success;
  final dynamic data;
  final String? error;
  final int? statusCode;

  ApiResponse({required this.success, this.data, this.error, this.statusCode});
}

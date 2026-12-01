"""
WorkSphere HR - Authentication Views
"""
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.http import require_POST
from datetime import timedelta

from apps.authentication.models import LoginHistory


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard:home')

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        remember_me = request.POST.get('remember_me')

        if not email or not password:
            messages.error(request, 'Email and password are required.')
            return render(request, 'auth/login.html')

        # Check the lock before verifying the password so a locked account
        # cannot be used to confirm a guessed password.
        from apps.authentication.models import User as UserModel
        existing = UserModel.objects.filter(email__iexact=email).first()
        if existing and existing.is_locked:
            messages.error(request, 'Account temporarily locked due to failed attempts. Try again later.')
            return render(request, 'auth/login.html')

        user = authenticate(request, username=email, password=password)

        if user is not None:
            if not user.is_active:
                messages.error(request, 'Your account has been deactivated. Contact HR.')
                return render(request, 'auth/login.html')

            if user.is_locked:
                messages.error(request, f'Account temporarily locked. Try after {user.locked_until.strftime("%H:%M")}.')
                return render(request, 'auth/login.html')

            login(request, user)

            # Reset failed attempts
            user.failed_login_attempts = 0
            user.locked_until = None
            user.last_login_ip = get_client_ip(request)
            user.save(update_fields=['failed_login_attempts', 'locked_until', 'last_login_ip'])

            # Session expiry
            if not remember_me:
                request.session.set_expiry(0)  # Browser session
            else:
                request.session.set_expiry(timedelta(days=7))  # 7 days

            # Log login
            try:
                LoginHistory.objects.create(
                    user=user,
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                    is_successful=True
                )
            except Exception as e:
                pass  # Continue even if login history logging fails

            # Redirect only to a local URL to avoid an open redirect.
            next_url = request.GET.get('next', '')
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()},
                                                             require_https=request.is_secure()):
                return redirect(next_url)
            return redirect('dashboard:home')
        else:
            # Increment failed attempts
            from apps.authentication.models import User as UserModel
            try:
                failed_user = UserModel.objects.get(email__iexact=email)
                failed_user.failed_login_attempts += 1
                if failed_user.failed_login_attempts >= 5:
                    failed_user.locked_until = timezone.now() + timedelta(minutes=30)
                # Same message whether or not the email exists, so accounts cannot be enumerated.
                messages.error(request, 'Invalid email or password.')
                failed_user.save(update_fields=['failed_login_attempts', 'locked_until'])
                # Log failed login attempt
                try:
                    LoginHistory.objects.create(
                        user=failed_user,
                        ip_address=get_client_ip(request),
                        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                        is_successful=False
                    )
                except Exception:
                    pass  # Continue even if logging fails
            except UserModel.DoesNotExist:
                messages.error(request, 'Invalid email or password.')

    return render(request, 'auth/login.html')


@login_required
def logout_view(request):
    # Update logout time
    LoginHistory.objects.filter(
        user=request.user, logout_time__isnull=True
    ).update(logout_time=timezone.now())

    logout(request)
    messages.success(request, 'You have been signed out successfully.')
    return redirect('authentication:login')


@login_required
def change_password_view(request):
    if request.method == 'POST':
        current = request.POST.get('current_password')
        new_pass = request.POST.get('new_password')
        confirm = request.POST.get('confirm_password')

        if not request.user.check_password(current):
            messages.error(request, 'Current password is incorrect.')
        elif new_pass != confirm:
            messages.error(request, 'Passwords do not match.')
        elif (password_errors := _password_errors(new_pass, request.user)):
            for error in password_errors:
                messages.error(request, error)
        else:
            request.user.set_password(new_pass)
            request.user.password_changed_at = timezone.now()
            request.user.must_change_password = False
            request.user.save()
            messages.success(request, 'Password changed successfully. Please sign in again.')
            logout(request)
            return redirect('authentication:login')

    return render(request, 'auth/change_password.html')


def forgot_password_view(request):
    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        from apps.authentication.models import User
        try:
            user = User.objects.get(email__iexact=email)
            # Send password reset email (task)
            from apps.notifications.tasks import send_password_reset_email
            send_password_reset_email.delay(str(user.id))
        except User.DoesNotExist:
            pass
        messages.success(request, 'If this email exists, a reset link has been sent.')
        return redirect('authentication:login')

    return render(request, 'auth/forgot_password.html')


def reset_password_view(request, token):
    """Complete a reset started from the emailed link (token stored by send_password_reset_email)."""
    from apps.authentication.models import User
    cache_key = f'password_reset_{token}'
    user_id = cache.get(cache_key)
    user = User.objects.filter(id=user_id, is_active=True).first() if user_id else None
    if not user:
        messages.error(request, 'This reset link is invalid or has expired. Request a new one.')
        return redirect('authentication:forgot_password')

    if request.method == 'POST':
        new_pass = request.POST.get('new_password', '')
        confirm = request.POST.get('confirm_password', '')
        if new_pass != confirm:
            messages.error(request, 'Passwords do not match.')
        elif (password_errors := _password_errors(new_pass, user)):
            for error in password_errors:
                messages.error(request, error)
        else:
            user.set_password(new_pass)
            user.password_changed_at = timezone.now()
            user.must_change_password = False
            user.failed_login_attempts = 0
            user.locked_until = None
            user.save()
            cache.delete(cache_key)
            messages.success(request, 'Password reset successfully. Please sign in.')
            return redirect('authentication:login')

    return render(request, 'auth/reset_password.html', {'token': token})


def _password_errors(password, user):
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        return list(exc.messages)
    return []


def get_client_ip(request):
    x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded:
        return x_forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')

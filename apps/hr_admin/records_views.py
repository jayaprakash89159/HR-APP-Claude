"""Portal screens for every record type (see apps/hr_admin/records.py)."""
import csv
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import router, transaction
from django.db.models import ProtectedError, RestrictedError
from django.db.models.deletion import Collector
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import capfirst

from . import records as R


def _entry_or_404(request, app_label, model_name):
    if not getattr(request.user, 'is_admin_portal', False):
        raise PermissionDenied('Admin access required.')
    entry = R.get_entry(app_label, model_name)
    if not entry:
        raise Http404('Unknown record type')
    return entry


def _object_or_404(entry, pk):
    model = entry.model
    try:
        return model._default_manager.get(pk=pk)
    except (model.DoesNotExist, ValueError, Exception):
        raise Http404('Record not found')


def _list_url(entry):
    return reverse('hr_admin:records_list', args=[entry.app_label, entry.model_name])


def _ctx(entry, **extra):
    model = entry.model
    return {'entry': entry, 'section': entry.section, 'verbose': capfirst(str(model._meta.verbose_name)),
            'list_url': _list_url(entry), **extra}


@login_required
def index(request):
    if not getattr(request.user, 'is_admin_portal', False):
        raise PermissionDenied('Admin access required.')
    groups = []
    for section in R.SECTIONS:
        items = []
        for entry in section.entries:
            try:
                model = entry.model
            except LookupError:
                continue
            perms = R.permissions(request, entry)
            if not perms['view']:
                continue
            items.append({'entry': entry, 'count': model._default_manager.count(), 'perms': perms,
                          'url': _list_url(entry)})
        if items:
            groups.append({'section': section, 'items': items})
    return render(request, 'hr_admin/records/index.html', {'groups': groups})


def _filtered_queryset(request, entry):
    model = entry.model
    ma = R.model_admin(model)
    qs = ma.get_queryset(request)
    term = request.GET.get('q', '').strip()
    qs = R.search(request, ma, model, qs, term)
    qs, widgets = R.filters(request, ma, model, qs)
    return ma, qs, term, widgets


@login_required
def list_view(request, app_label, model_name):
    entry = _entry_or_404(request, app_label, model_name)
    perms = R.permissions(request, entry)
    if not perms['view']:
        raise PermissionDenied('You do not have access to these records.')
    model = entry.model

    if request.method == 'POST' and request.POST.get('action') == 'delete_selected':
        if not perms['delete']:
            raise PermissionDenied('You cannot delete these records.')
        ids = request.POST.getlist('ids')
        objs = [o for o in model._default_manager.filter(pk__in=ids)
                if R.permissions(request, entry, o)['delete']]
        if not objs:
            messages.error(request, 'Select at least one record you are allowed to delete.')
            return redirect(request.get_full_path())
        if request.POST.get('confirm') == 'yes':
            return _do_delete(request, entry, objs, _list_url(entry))
        return render(request, 'hr_admin/records/delete.html',
                      _ctx(entry, objects=objs, summary=_delete_summary(objs), bulk=True, ids=[str(o.pk) for o in objs]))

    ma, qs, term, widgets = _filtered_queryset(request, entry)
    columns = R.list_columns(ma, model)
    headers = []
    order_param = request.GET.get('o', '')
    ordering = R.default_ordering(request, ma, model)
    for i, name in enumerate(columns):
        field = R.column_order_field(name, model, ma)
        state = ''
        if field and order_param in (str(i), f'-{i}'):
            desc = order_param.startswith('-')
            ordering = [('-' if desc else '') + field.lstrip('-')]
            state = 'desc' if desc else 'asc'
        headers.append({'label': R.column_label(name, model, ma), 'index': i, 'sortable': bool(field),
                        'state': state, 'next': f'-{i}' if state == 'asc' else str(i)})
    qs = qs.order_by(*ordering)
    if model._meta.ordering or ordering:
        pass
    related = [f.name for f in model._meta.concrete_fields if f.is_relation and f.many_to_one]
    if related:
        qs = qs.select_related(*related[:6])

    per_page = request.GET.get('per', '25')
    per_page = int(per_page) if per_page in ('25', '50', '100') else 25
    page = Paginator(qs, per_page).get_page(request.GET.get('page'))
    rows = [{'pk': str(o.pk), 'cells': [R.cell(o, c, ma) for c in columns],
             'can_delete': perms['delete'] and not R.is_self_locked(request, entry, o)} for o in page.object_list]

    params = request.GET.copy()
    params.pop('page', None)
    params_no_order = params.copy()
    params_no_order.pop('o', None)
    return render(request, 'hr_admin/records/list.html', _ctx(
        entry, perms=perms, headers=headers, rows=rows, page=page, term=term, filters=widgets,
        query=params.urlencode(), query_no_order=params_no_order.urlencode(), per_page=per_page,
        total=page.paginator.count, has_filters=bool(term or any(w['value'] for w in widgets))))


@login_required
def export_view(request, app_label, model_name):
    entry = _entry_or_404(request, app_label, model_name)
    if not R.permissions(request, entry)['view']:
        raise PermissionDenied('You do not have access to these records.')
    model = entry.model
    ma, qs, term, widgets = _filtered_queryset(request, entry)
    fields = R.csv_fields(model)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{model._meta.model_name}.csv"'
    writer = csv.writer(response)
    writer.writerow([capfirst(str(f.verbose_name)) for f in fields])
    for obj in qs.order_by(*R.default_ordering(request, ma, model))[:20000]:
        row = []
        for f in fields:
            value = getattr(obj, f.name, '')
            row.append('' if value is None else str(value))
        writer.writerow(row)
    return response


def _form_page(request, entry, obj):
    model = entry.model
    ma = R.model_admin(model)
    perms = R.permissions(request, entry, obj)
    if obj is None and not perms['add']:
        raise PermissionDenied('You cannot add these records.')
    if not perms['view']:
        raise PermissionDenied('You do not have access to these records.')
    editable = perms['add'] if obj is None else perms['change']
    layout = R.fieldsets(request, ma, model, obj)
    FormClass, form_names = R.form_class(request, ma, model, obj, layout)

    if request.method == 'POST':
        if not editable:
            raise PermissionDenied('You cannot change this record.')
        form = FormClass(request.POST, request.FILES, instance=obj)
        inlines = R.inline_formsets(request, ma, model, obj, request.POST, request.FILES)
        ok = form.is_valid() and all(i['formset'].is_valid() for i in inlines)
        if ok:
            candidate = form.instance
            employee = getattr(candidate, 'employee', None) if hasattr(candidate, 'employee_id') else None
            if f'{entry.app_label}.{entry.model_name}' in R.SELF_LOCKED and employee and \
                    employee.user_id == request.user.id:
                form.add_error(None, 'You cannot create or change this record for yourself.')
                ok = False
        if ok:
            with transaction.atomic():
                saved = form.save(commit=False)
                new_password = form.cleaned_data.get('new_password')
                if new_password:
                    saved.set_password(new_password)
                saved.save()
                form.save_m2m()
                for i in inlines:
                    i['formset'].instance = saved
                    i['formset'].save()
            messages.success(request, f'{capfirst(str(model._meta.verbose_name))} "{saved}" saved.')
            if request.POST.get('next') == 'add':
                return redirect(reverse('hr_admin:records_add', args=[entry.app_label, entry.model_name]))
            if request.POST.get('next') == 'stay':
                return redirect(reverse('hr_admin:records_edit', args=[entry.app_label, entry.model_name, saved.pk]))
            return redirect(_list_url(entry))
    else:
        initial = {k: v for k, v in request.GET.items() if k in form_names}
        form = FormClass(instance=obj, initial=initial)
        inlines = R.inline_formsets(request, ma, model, obj, readonly=not editable)

    if not editable:
        for f in form.fields.values():
            f.disabled = True
    sections = []
    for title, names in layout:
        items = []
        for n in names:
            if n in form.fields:
                items.append({'kind': 'field', 'field': form[n]})
        ro = R.readonly_values(request, ma, model, obj, [(title, names)], form_names)
        for n in names:
            if n in ro:
                items.append({'kind': 'readonly', 'label': ro[n][0], 'value': ro[n][1]})
        if items:
            sections.append({'title': title, 'items': items})
    if 'new_password' in form.fields:
        sections.append({'title': 'Password', 'items': [{'kind': 'field', 'field': form['new_password']}]})

    return render(request, 'hr_admin/records/form.html', _ctx(
        entry, obj=obj, form=form, sections=sections, inlines=inlines, perms=perms, editable=editable,
        self_locked=obj is not None and R.is_self_locked(request, entry, obj),
        delete_url=reverse('hr_admin:records_delete', args=[entry.app_label, entry.model_name, obj.pk]) if obj else '',
        multipart=any(getattr(f.field.widget, 'needs_multipart_form', False) for f in form)
        or any(i['formset'].is_multipart() for i in inlines)))


@login_required
def add_view(request, app_label, model_name):
    entry = _entry_or_404(request, app_label, model_name)
    return _form_page(request, entry, None)


@login_required
def edit_view(request, app_label, model_name, pk):
    entry = _entry_or_404(request, app_label, model_name)
    return _form_page(request, entry, _object_or_404(entry, pk))


def _delete_summary(objs):
    collector = Collector(using=router.db_for_write(type(objs[0])))
    try:
        collector.collect(objs)
    except (ProtectedError, RestrictedError) as exc:
        blocked = Counter(capfirst(str(o._meta.verbose_name_plural)) for o in exc.protected_objects
                          if hasattr(o, '_meta')) if hasattr(exc, 'protected_objects') else Counter()
        return {'blocked': sorted(blocked.items()), 'cascade': []}
    cascade = Counter()
    for model, instances in collector.data.items():
        cascade[capfirst(str(model._meta.verbose_name_plural))] += len(instances)
    for qs in collector.fast_deletes:
        try:
            n = qs.count()
        except Exception:
            n = 0
        if n:
            cascade[capfirst(str(qs.model._meta.verbose_name_plural))] += n
    return {'blocked': [], 'cascade': sorted(cascade.items())}


def _do_delete(request, entry, objs, back):
    try:
        with transaction.atomic():
            for o in objs:
                o.delete()
    except (ProtectedError, RestrictedError):
        messages.error(request, 'These records are still used elsewhere, so they cannot be deleted.')
        return redirect(back)
    messages.success(request, f'Deleted {len(objs)} record{"s" if len(objs) != 1 else ""}.')
    return redirect(_list_url(entry))


@login_required
def delete_view(request, app_label, model_name, pk):
    entry = _entry_or_404(request, app_label, model_name)
    obj = _object_or_404(entry, pk)
    if not R.permissions(request, entry, obj)['delete']:
        raise PermissionDenied('You cannot delete this record.')
    if request.method == 'POST':
        return _do_delete(request, entry, [obj], reverse('hr_admin:records_edit', args=[app_label, model_name, pk]))
    return render(request, 'hr_admin/records/delete.html',
                  _ctx(entry, objects=[obj], summary=_delete_summary([obj]), bulk=False))

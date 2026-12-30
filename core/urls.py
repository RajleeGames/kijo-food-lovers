from django.urls import path
from . import pricing, branches, sms_views, sms_center
from . import base_unit_correction
from . import expense_views
from . import views, inventory, orders, qz_print

from . import stock_print

from . import quick_stock

urlpatterns = [
    path('sms/', sms_center.hub, name='sms_hub'),
    path('sms/history/', sms_views.history, name='sms_history'),
    path('sms/compose/', sms_center.compose, name='sms_compose'),
    path('sms/campaigns/', sms_center.campaigns, name='sms_campaigns'),
    path('sms/campaigns/<int:pk>/', sms_center.campaign_detail, name='sms_campaign_detail'),
    path('sms/campaigns/<int:pk>/confirm/', sms_center.confirm, name='sms_campaign_confirm'),
    path('sms/campaigns/<int:pk>/cancel/', sms_center.cancel, name='sms_campaign_cancel'),
    path('sms/contacts/', sms_center.contacts, name='sms_contacts'),
    path('sms/contacts/new/', sms_center.contact_edit, name='sms_contact_new'),
    path('sms/contacts/<int:pk>/edit/', sms_center.contact_edit, name='sms_contact_edit'),
    path('sms/contacts/sync/', sms_center.sync_contacts, name='sms_contacts_sync'),
    path('sms/templates/', sms_views.configure, {'section':'templates'}, name='sms_templates'),
    path('sms/templates/new/', sms_center.template_edit, name='sms_template_new'),
    path('sms/templates/<int:pk>/edit/', sms_center.template_edit, name='sms_template_edit'),
    path('sms/automations/', sms_views.configure, {'section':'automations'}, name='sms_automations'),
    path('sms/settings/', sms_views.configure, name='sms_settings'),
    path('sms/send/', sms_views.manual_send, name='sms_send'),
    path('sms/<int:pk>/retry/', sms_views.retry, name='sms_retry'),
    path('sms/balance/', sms_views.credit_balance, name='sms_balance'),
    path('branches/', branches.listing, name='branches'),
    path('branches/add/', branches.edit, name='branch_create'),
    path('branches/<int:pk>/edit/', branches.edit, name='branch_edit'),
    path('branches/switch/', branches.switch, name='branch_switch'),
    path('branches/transfers/', branches.transfers, name='branch_transfers'),
    path('printer/',qz_print.setup,name='printer_setup'),
    path('language/',orders.language), path('orders/',orders.listing,name='orders'), path('order/<int:pk>/',orders.detail,name='order'),
    path('stock/quick-correction/<int:pk>/save/', quick_stock.quick_stock_save, name='quick_stock_save'),
    path('stock/quick-correction/', quick_stock.quick_stock, name='quick_stock'),
    path('stocktakes/<int:pk>/print-count/', stock_print.stocktake_count_print, name='stocktake_count_print'),
    path('stock/print-count/', stock_print.stock_count_print, name='stock_count_print'),
    path('products/<int:pk>/base-unit/', base_unit_correction.base_unit_edit, name='base_unit_edit'),
    path('login/', orders.signin, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('', views.dashboard, name='dashboard'),

    path('pos/', views.pos, name='pos'),
    path('pos/checkout/', orders.submit, name='pos_checkout'),

    path('products/', views.products, name='products'),
    path('products/add/', views.product_create, name='product_create'),
    path('products/<int:pk>/edit/', views.product_edit, name='product_edit'),
    path('products/<int:pk>/toggle/', views.product_toggle, name='product_toggle'),
    path('products/<int:pk>/delete/', views.product_delete, name='product_delete'),

    path('units/<int:pk>/update/', pricing.unit_edit, name='unit_update'),
    path('units/<int:pk>/delete/', pricing.archive_unit, name='unit_delete'),

    path('categories/add/', views.category_create, name='category_create'),
    path('categories/<int:pk>/update/', views.category_update, name='category_update'),
    path('categories/<int:pk>/delete/', views.category_delete, name='category_delete'),

    path('stock/', views.stock, name='stock'),
    path('stock/cost-review/', inventory.cost_review_list, name='cost_review_list'),
    path('stock/product/<int:pk>/', inventory.stock_detail, name='stock_detail'),
    path('stock/batch/<int:pk>/cost/', inventory.stock_batch_cost_edit, name='stock_batch_cost_edit'),
    path('stock/opening/', views.opening_stock, name='opening_stock'),
    path('stock/opening/<int:pk>/delete/', views.opening_batch_delete, name='opening_batch_delete'),
    path('stock/adjust/', views.stock_adjust, name='stock_adjust'),

    path('purchases/', views.purchases, name='purchases'),
    path('purchases/add/', views.purchase_create, name='purchase_create'),
    path('purchases/<int:pk>/edit/', views.purchase_edit, name='purchase_edit'),
    path('purchases/<int:pk>/delete/', views.purchase_delete, name='purchase_delete'),

    path('sales/', views.sales, name='sales'),
    path('sales/<int:pk>/', views.sale_detail, name='sale_detail'),
    path('sales/<int:pk>/void/', views.sale_void, name='sale_void'),

    path('debts/', views.debts, name='debts'),
    path('debts/customers/<int:pk>/', views.customer_detail, name='customer_detail'),
    path('debts/customers/<int:pk>/edit/', views.customer_edit, name='customer_edit'),
    path('debts/customers/<int:pk>/toggle/', views.customer_toggle, name='customer_toggle'),
    path('debts/customers/<int:pk>/payments/add/', views.customer_payment_create, name='customer_payment_create'),
    path('debts/payments/<int:pk>/void/', views.customer_payment_void, name='customer_payment_void'),

    path(
    'ninaowadai/',
    views.ninaowadai,
    name='ninaowadai'
),

path(
    'ninaowadai/<int:pk>/payments/add/',
    views.ninaowadai_payment_create,
    name='ninaowadai_payment_create'
),

path(
    'ninaowadai/<int:pk>/delete/',
    views.ninaowadai_delete,
    name='ninaowadai_delete'
),

    path('end-day/', views.end_day, name='end_day'),
    path('end-day/<int:pk>/amend/', views.cash_closing_amend, name='cash_closing_amend'),

    path('stocktakes/', views.stocktakes, name='stocktakes'),
    path('stocktakes/<int:pk>/', views.stocktake_detail, name='stocktake_detail'),

    path('data-tools/', views.data_tools, name='data_tools'),
    path('data-tools/export/<str:kind>/', views.export_csv, name='export_csv'),
    path('data-tools/export-all/', views.export_all_zip, name='export_all_zip'),
    path('data-tools/backup/', views.backup_download, name='backup_download'),

    path('expenses/', expense_views.expenses, name='expenses'),
    path('expenses/<int:pk>/edit/', expense_views.expense_edit, name='expense_edit'),
    path('expenses/<int:pk>/delete/', views.expense_delete, name='expense_delete'),

    path('reports/', views.reports, name='reports'),

    path('users/', views.users, name='users'),
    path('users/add/', views.user_create, name='user_create'),
    path('users/<int:pk>/edit/', views.user_edit, name='user_edit'),
    path('users/<int:pk>/toggle/', views.user_toggle, name='user_toggle'),
    path('users/<int:pk>/delete/', views.user_delete, name='user_delete'),

    path('settings/', views.settings_view, name='settings'),


    # ============================================================
# QZ TRAY
# ============================================================

path(
    'qz/cert/',
    qz_print.certificate,
    name='qz_certificate'
),

path(
    'qz/sign/',
    qz_print.sign,
    name='qz_sign'
),
]

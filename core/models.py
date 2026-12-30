from decimal import Decimal
from uuid import uuid4
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone
from .login_image import validate_login_background

from .branch_context import ScopedManager, current_branch_id

ZERO = Decimal("0")


class Branch(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=180, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name', 'pk']

    def __str__(self):
        return self.name


class ShopSettings(models.Model):
    name = models.CharField(max_length=120, default="KIJO FOOD LOVERS")
    phone = models.CharField(max_length=50, blank=True)
    tin = models.CharField(max_length=32, blank=True, default="")
    domain = models.CharField(max_length=128, default="kijofoodlovers.store")
    logo = models.ImageField(
        validators=[validate_login_background],
        upload_to="branding/",
        blank=True,
        null=True,
    )
    login_background = models.ImageField(
        upload_to="branding/login/",
        blank=True,
        null=True,
        validators=[validate_login_background],
    )
    address = models.CharField(max_length=180, blank=True)
    receipt_footer = models.CharField(
        max_length=180, default="Asante sana! Karibu tena. Thank you!"
    )
    currency = models.CharField(max_length=10, default="TZS")
    low_stock_default = models.DecimalField(max_digits=14, decimal_places=3, default=5)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def receipt_snapshot(self, branch=None):
        """Store identity as it appeared on an order/receipt."""
        data = {k: getattr(self, k) for k in
                ('name', 'address', 'phone', 'tin', 'domain', 'receipt_footer')}
        if branch is None and current_branch_id() is not None:
            branch = Branch.objects.filter(pk=current_branch_id()).first()
        if branch:
            data.update(branch=branch.name, branch_code=branch.code,
                        address=branch.address or self.address, phone=branch.phone or self.phone)
        return data

    def __str__(self):
        return self.name


class UserProfile(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=1)
    ROLE_CHOICES = [("admin", "Admin"), ("manager", "Manager"), ("cashier", "Cashier")]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="cashier")

    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name


class Product(models.Model):

    BASE_UNIT_CHOICES = [
        ("PCS", "Piece"),
        ("BTL", "Bottle"),
        ("CARTON", "Carton"),
        ("KG", "Kilogram"),
        ("G", "Gram"),
        ("L", "Litre"),
        ("ML", "Millilitre"),
        ("M", "Metre"),
        ("CM", "Centimetre"),
        ("M2", "Square Metre"),
    ]

    name = models.CharField(max_length=120, unique=True)

    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="products"
    )

    base_unit = models.CharField(max_length=10, choices=BASE_UNIT_CHOICES)

    low_stock_level = models.DecimalField(max_digits=14, decimal_places=3, default=5)

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def stock_qty(self):
        return self.batches.aggregate(v=Sum("quantity_remaining_base"))["v"] or ZERO

    @property
    def stock_value(self):
        return sum(
            (b.quantity_remaining_base * b.unit_cost_base for b in self.batches.all()),
            ZERO,
        )

    @property
    def is_low_stock(self):
        return self.stock_qty <= self.low_stock_level


class ProductUnit(models.Model):
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="selling_units"
    )
    name = models.CharField(max_length=60)
    symbol = models.CharField(max_length=20)
    conversion_to_base = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    selling_price = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(ZERO)]
    )
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("product", "name")
        ordering = ["product__name", "conversion_to_base"]

    def __str__(self):
        return f"{self.product.name} - {self.name}"


class Purchase(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    supplier_name = models.CharField(max_length=120, blank=True)
    invoice_number = models.CharField(max_length=80, blank=True)
    purchased_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def total(self):
        return self.items.aggregate(v=Sum("total_cost"))["v"] or ZERO

    def __str__(self):
        return f"PUR-{self.pk:05d}" if self.pk else "Purchase"


class PurchaseItem(models.Model):
    BRANCH_LOOKUP = "purchase__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    purchase = models.ForeignKey(
        Purchase, on_delete=models.CASCADE, related_name="items"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    unit = models.ForeignKey(ProductUnit, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    base_quantity = models.DecimalField(max_digits=14, decimal_places=3)
    cost_per_unit = models.DecimalField(max_digits=14, decimal_places=2)
    total_cost = models.DecimalField(max_digits=14, decimal_places=2)
    unit_cost_base = models.DecimalField(max_digits=18, decimal_places=6)


class StockBatch(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    SOURCE_CHOICES = [("OPENING", "Opening Stock"), ("PURCHASE", "Purchase"), ("TRANSFER", "Branch transfer")]
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="batches"
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    purchase_item = models.OneToOneField(
        PurchaseItem,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="batch",
    )
    reference = models.CharField(max_length=100, blank=True)
    quantity_received_base = models.DecimalField(max_digits=14, decimal_places=3)
    quantity_remaining_base = models.DecimalField(max_digits=14, decimal_places=3)
    unit_cost_base = models.DecimalField(max_digits=18, decimal_places=6)
    received_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["received_at", "id"]

    def __str__(self):
        return f"{self.product.name} / {self.source} / {self.quantity_remaining_base}"


class Customer(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True, db_index=True)
    email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name

    @property
    def credit_sales_total(self):
        return (
            self.credit_sales.filter(
                status="completed", payment_method="debt"
            ).aggregate(v=Sum("grand_total"))["v"]
            or ZERO
        )

    @property
    def payments_total(self):
        return (
            self.payments.filter(is_voided=False).aggregate(v=Sum("amount"))["v"]
            or ZERO
        )

    @property
    def current_balance(self):
        balance = self.credit_sales_total - self.payments_total
        return balance if balance > ZERO else ZERO

    @property
    def is_debtor(self):
        return self.current_balance > ZERO


class Sale(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    STATUS_CHOICES = [("completed", "Completed"), ("voided", "Voided")]
    PAYMENT_CHOICES = [
        ("cash", "Cash"),
        ("mobile_money", "Mobile Money"),
        ("bank", "Bank"),
        ("debt", "Debt"),
    ]
    receipt_no = models.CharField(max_length=30, unique=True, blank=True, null=True)
    payment_method = models.CharField(
        max_length=30, choices=PAYMENT_CHOICES, default="cash"
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="credit_sales",
    )
    customer_name = models.CharField(max_length=120, blank=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    item_discount_total = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    sale_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cogs_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    profit_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="completed"
    )
    sold_at = models.DateTimeField(default=timezone.now)
    cashier = models.ForeignKey(User, on_delete=models.PROTECT, related_name="sales")
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="voided_sales",
    )
    void_reason = models.CharField(max_length=180, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sold_at", "-id"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.receipt_no:
            self.receipt_no = f"CS-{self.pk:06d}"
            super().save(update_fields=["receipt_no"])

    def __str__(self):
        return self.receipt_no or f"Sale {self.pk}"


class CustomerPayment(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    METHOD_CHOICES = [
        ("cash", "Cash"),
        ("mobile_money", "Mobile Money"),
        ("bank", "Bank"),
    ]
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    method = models.CharField(max_length=30, choices=METHOD_CHOICES, default="cash")
    reference = models.CharField(max_length=100, blank=True)
    notes = models.CharField(max_length=180, blank=True)
    paid_at = models.DateTimeField(default=timezone.now)
    received_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="customer_payments_received"
    )
    is_voided = models.BooleanField(default=False)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="voided_customer_payments",
    )
    void_reason = models.CharField(max_length=180, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_at", "-id"]

    def __str__(self):
        return f"{self.customer.name} - {self.amount}"


class SaleItem(models.Model):
    BRANCH_LOOKUP = "sale__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    unit = models.ForeignKey(ProductUnit, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    conversion_to_base = models.DecimalField(max_digits=14, decimal_places=3)
    base_quantity = models.DecimalField(max_digits=14, decimal_places=3)
    normal_unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    line_subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    final_total = models.DecimalField(max_digits=14, decimal_places=2)
    cost_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    profit_before_sale_discount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )


class SaleAllocation(models.Model):
    BRANCH_LOOKUP = "sale_item__sale__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    sale_item = models.ForeignKey(
        SaleItem, on_delete=models.CASCADE, related_name="allocations"
    )
    batch = models.ForeignKey(
        StockBatch, on_delete=models.PROTECT, related_name="sale_allocations"
    )
    quantity_base = models.DecimalField(max_digits=14, decimal_places=3)
    unit_cost_base = models.DecimalField(max_digits=18, decimal_places=6)
    cost_total = models.DecimalField(max_digits=14, decimal_places=2)


class StockAdjustment(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    TYPE_CHOICES = [("increase", "Increase"), ("decrease", "Decrease")]
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="adjustments"
    )
    adjustment_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    quantity_base = models.DecimalField(max_digits=14, decimal_places=3)
    reason = models.CharField(max_length=180)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class Expense(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()

    CATEGORY_CHOICES = [
        ("electricity", "Electricity"),
        ("water", "Water"),
        ("Food", "Food"),
        ("transport", "Transport"),
        ("fuel", "Fuel"),
        ("rent", "Rent"),
        ("salary", "Salary / Wages"),
        ("loading", "Loading & Offloading"),
        ("delivery", "Customer Delivery"),
        ("maintenance", "Repairs & Maintenance"),
        ("office", "Office Expenses"),
        ("internet", "Internet & Communication"),
        ("cleaning", "Cleaning"),
        ("security", "Security"),
        ("bank_charges", "Bank / Mobile Money Charges"),
        ("licenses", "Licenses & Permits"),
        ("marketing", "Marketing / Advertising"),
        ("stationery", "Stationery"),
        ("packaging", "Packaging"),
        ("other", "Other"),
    ]

    category = models.CharField(
        max_length=30, choices=CATEGORY_CHOICES, default="other"
    )

    description = models.CharField(max_length=180)

    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )

    expense_date = models.DateField(default=timezone.localdate)

    created_by = models.ForeignKey(User, on_delete=models.PROTECT)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-expense_date", "-id"]

    def __str__(self):
        return f"{self.get_category_display()} - {self.amount}"


class CashClosing(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    cashier = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="cash_closings"
    )
    close_date = models.DateField(default=timezone.localdate)
    opening_float = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(ZERO)]
    )
    cash_sales = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    mobile_money_sales = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bank_sales = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    debt_sales = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    debt_cash_collected = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    debt_mobile_collected = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    debt_bank_collected = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    sale_count = models.PositiveIntegerField(default=0)
    debt_payment_count = models.PositiveIntegerField(default=0)
    cash_paid_out = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(ZERO)]
    )
    expected_cash = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    counted_cash = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(ZERO)]
    )
    difference = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notes = models.CharField(max_length=240, blank=True)
    closed_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="cash_closings_recorded"
    )
    closed_at = models.DateTimeField(auto_now_add=True)
    amended_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cash_closings_amended",
    )
    amended_at = models.DateTimeField(null=True, blank=True)
    amendment_reason = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ["-close_date", "-closed_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "cashier", "close_date"], name="unique_branch_cashier_closing"
            )
        ]

    @property
    def reference(self):
        return f"CLOSE-{self.pk:05d}" if self.pk else "Closing"

    @property
    def sales_total(self):
        return (
            self.cash_sales
            + self.mobile_money_sales
            + self.bank_sales
            + self.debt_sales
        )

    @property
    def debt_collected_total(self):
        return (
            self.debt_cash_collected
            + self.debt_mobile_collected
            + self.debt_bank_collected
        )

    def __str__(self):
        return f"{self.cashier.username} - {self.close_date}"


class Stocktake(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("posted", "Posted"),
        ("cancelled", "Cancelled"),
    ]
    count_date = models.DateField(default=timezone.localdate)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    notes = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="stocktakes_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    posted_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stocktakes_posted",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stocktakes_cancelled",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-count_date", "-created_at", "-id"]

    @property
    def reference(self):
        return f"STK-{self.pk:05d}" if self.pk else "Stocktake"

    @property
    def total_variance_lines(self):
        return self.lines.exclude(difference_base=0).count()

    def __str__(self):
        return self.reference


class StocktakeLine(models.Model):
    BRANCH_LOOKUP = "stocktake__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    stocktake = models.ForeignKey(
        Stocktake, on_delete=models.CASCADE, related_name="lines"
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="stocktake_lines"
    )
    system_qty_base = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    counted_input_qty = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
    count_unit = models.ForeignKey(
        ProductUnit,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stocktake_lines",
    )
    count_unit_name = models.CharField(max_length=60, blank=True)
    count_unit_symbol = models.CharField(max_length=20, blank=True)
    count_conversion = models.DecimalField(max_digits=14, decimal_places=3, default=1)
    counted_qty_base = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
    difference_base = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    unit_cost_base = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    adjustment = models.OneToOneField(
        StockAdjustment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stocktake_line",
    )

    class Meta:
        ordering = ["product__name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["stocktake", "product"], name="unique_product_per_stocktake"
            )
        ]

    def __str__(self):
        return f"{self.stocktake.reference} - {self.product.name}"


class PersonalReceivable(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True)

    amount_owed = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )

    owed_date = models.DateField(default=timezone.localdate)
    due_date = models.DateField(null=True, blank=True)

    notes = models.CharField(max_length=240, blank=True)

    created_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="personal_receivables_created"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-owed_date", "-id"]

    @property
    def reference(self):
        return f"OWE-{self.pk:05d}" if self.pk else "Receivable"

    @property
    def payments_total(self):
        return self.payments.aggregate(v=Sum("amount"))["v"] or ZERO

    @property
    def balance(self):
        remaining = self.amount_owed - self.payments_total
        return remaining if remaining > ZERO else ZERO

    @property
    def is_paid(self):
        return self.balance <= ZERO

    def __str__(self):
        return f"{self.name} - {self.amount_owed}"


class PersonalReceivablePayment(models.Model):
    BRANCH_LOOKUP = "receivable__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    METHOD_CHOICES = [
        ("cash", "Cash"),
        ("mobile_money", "Mobile Money"),
        ("bank", "Bank"),
    ]

    receivable = models.ForeignKey(
        PersonalReceivable, on_delete=models.CASCADE, related_name="payments"
    )

    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )

    method = models.CharField(max_length=30, choices=METHOD_CHOICES, default="cash")

    reference = models.CharField(max_length=100, blank=True)
    notes = models.CharField(max_length=180, blank=True)

    paid_at = models.DateTimeField(default=timezone.now)

    received_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="personal_receivable_payments_received",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_at", "-id"]

    def __str__(self):
        return f"{self.receivable.name} - {self.amount}"


class Order(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, default=current_branch_id)
    objects = ScopedManager()
    all_objects = models.Manager()
    bill_discount=models.DecimalField(max_digits=14,decimal_places=2,default=0)
    phone=models.CharField(max_length=50,blank=True)
    key = models.UUIDField(unique=True)
    status = models.CharField(max_length=12, default="pending")
    shop = models.JSONField()
    customer = models.CharField(max_length=120, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    clerk = models.ForeignKey(User, on_delete=models.PROTECT)
    verified_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, related_name="checks"
    )
    verified_at = models.DateTimeField(null=True)
    cancelled_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, related_name="cancellations"
    )
    cancelled_at = models.DateTimeField(null=True)
    sale = models.OneToOneField(Sale, on_delete=models.PROTECT, null=True)
    tender = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    @property
    def number(self):
        return f"ORD-{self.pk:06d}"

    @property
    def total(self):
        return sum(x.amount for x in self.lines.all())-self.bill_discount

    @property
    def change(self):
        return self.tender - self.total


class Line(models.Model):
    BRANCH_LOOKUP = "order__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    discount=models.DecimalField(max_digits=14,decimal_places=2,default=0)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    unit = models.ForeignKey(ProductUnit, on_delete=models.PROTECT)
    label = models.CharField(max_length=200)
    qty = models.DecimalField(max_digits=14, decimal_places=3)
    base = models.DecimalField(max_digits=14, decimal_places=3)
    price = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
from django.conf import settings
class BuyingPriceCorrection(models.Model):
    BRANCH_LOOKUP = "batch__branch_id"
    objects = ScopedManager()
    all_objects = models.Manager()
    batch = models.ForeignKey('core.StockBatch', on_delete=models.PROTECT, related_name='buying_price_corrections')
    impact = models.JSONField(default=dict, blank=True)
    old_cost_base = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    new_cost_base = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    reason = models.CharField(max_length=240)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='buying_price_corrections')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']




class PricingAudit(models.Model):
    kind = models.CharField(max_length=30)
    product = models.ForeignKey('core.Product', on_delete=models.PROTECT, null=True, blank=True, related_name='pricing_audits')
    old_values = models.JSONField(default=dict)
    new_values = models.JSONField(default=dict)
    reason = models.CharField(max_length=240)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='pricing_audits')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


class StockTransfer(models.Model):
    key = models.UUIDField(default=uuid4, unique=True, editable=False)
    source = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='transfers_out')
    destination = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='transfers_in')
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity_base = models.DecimalField(max_digits=14, decimal_places=3)
    note = models.CharField(max_length=180, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']


class TransferAllocation(models.Model):
    transfer = models.ForeignKey(StockTransfer, on_delete=models.PROTECT, related_name='allocations')
    source_batch = models.ForeignKey(StockBatch, on_delete=models.PROTECT, related_name='transferred_out')
    destination_batch = models.OneToOneField(StockBatch, on_delete=models.PROTECT, related_name='transferred_in')
    quantity_base = models.DecimalField(max_digits=14, decimal_places=3)
    unit_cost_base = models.DecimalField(max_digits=18, decimal_places=6)


class SmsSettings(models.Model):
    MODES = [('off','Off'),('test','Test mode'),('live','Live')]
    sender = models.CharField(max_length=11, default='KIJO FOOD')
    mode = models.CharField(max_length=10, choices=MODES, default='test')
    blocked_numbers = models.TextField(blank=True,default='')
    sale_enabled = models.BooleanField(default=True)
    credit_enabled = models.BooleanField(default=True)
    repayment_enabled = models.BooleanField(default=True)
    sale_template = models.CharField(max_length=300, default='Asante {name}. Tumepokea TZS {amount} kwa {method}. Risiti {receipt}. {branch}. Karibu tena!')
    credit_template = models.CharField(max_length=300, default='Ndugu {name}, mkopo wako ni TZS {amount}. Kumbukumbu {receipt}. {branch}. Asante.')
    repayment_template = models.CharField(max_length=300, default='Asante {name}. Umelipa deni TZS {amount}. Salio TZS {balance}. Kumbukumbu {receipt}. {branch}.')

    @classmethod
    def get_solo(cls):
        return cls.objects.get_or_create(pk=1)[0]


class SmsContact(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT)
    objects = ScopedManager()
    all_objects = models.Manager()
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=12)
    opted_in = models.BooleanField(default=False)
    source = models.CharField(max_length=15, default='manual')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.UniqueConstraint(fields=['branch','phone'], name='sms_contact_branch_phone')]


class SmsTemplate(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT)
    objects = ScopedManager()
    all_objects = models.Manager()
    title = models.CharField(max_length=80)
    body = models.CharField(max_length=459)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['title','pk']


class SmsCampaign(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT)
    objects = ScopedManager()
    all_objects = models.Manager()
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=459)
    sender = models.CharField(max_length=11)
    mode = models.CharField(max_length=10)
    recipients = models.JSONField(default=list)
    state = models.CharField(max_length=12, choices=[('draft','Draft'),('submitted','Submitted'),('cancelled','Cancelled')], default='draft')
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    @property
    def number(self):
        return f'SMS-{self.pk:06d}'

    @property
    def recipient_count(self):
        return len(self.recipients)

    class Meta:
        ordering = ['-created_at','-pk']


class SmsMessage(models.Model):
    EVENTS = [('sale','Sale payment'),('credit','Credit sale'),('repayment','Debt repayment'),
              ('manual_credit','Other receivable'),('manual_repayment','Other debt repayment'),('manual','Manual SMS')]
    STATUSES = [('queued','Queued'),('sending','Sending'),('accepted','Submitted to Beem'),('delivered','Delivered'),
                ('undelivered','Undelivered'),('failed','Rejected'),('unknown','Needs review'),
                ('simulated','Simulated'),('skipped','Skipped')]
    branch = models.ForeignKey(Branch,on_delete=models.PROTECT)
    objects = ScopedManager()
    all_objects = models.Manager()
    campaign = models.ForeignKey(SmsCampaign, on_delete=models.PROTECT, null=True, blank=True, related_name='messages')
    event = models.CharField(max_length=24, choices=EVENTS)
    event_key = models.CharField(max_length=90, unique=True)
    source_id = models.PositiveBigIntegerField(null=True,blank=True)
    reference = models.CharField(max_length=50,blank=True)
    customer = models.CharField(max_length=120,blank=True)
    phone = models.CharField(max_length=40,blank=True)
    sender = models.CharField(max_length=11)
    body = models.TextField(blank=True)
    segments = models.PositiveSmallIntegerField(default=0)
    mode = models.CharField(max_length=10)
    status = models.CharField(max_length=15,choices=STATUSES,default='queued',db_index=True)
    reason = models.CharField(max_length=240,blank=True)
    provider_id = models.CharField(max_length=100,blank=True)
    attempts = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    attempted_at = models.DateTimeField(null=True,blank=True)
    accepted_at = models.DateTimeField(null=True,blank=True)
    last_checked_at = models.DateTimeField(null=True,blank=True)

    class Meta:
        ordering = ['-created_at','-pk']
        indexes = [models.Index(fields=['branch','status','created_at'])]

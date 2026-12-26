"""The "refurbished" condition is removed: what had it becomes "used" before the choice disappears."""


def migrate(cr, version):
    for table, column in (("product_template", "leaders_condition"), ("leaders_equipment_listing", "condition")):
        cr.execute("UPDATE %s SET %s = 'used' WHERE %s = 'refurbished'" % (table, column, column))

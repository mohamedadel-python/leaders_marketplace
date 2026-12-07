"""A machine may now have several models: the list starts with the model each product already has."""


def migrate(cr, version):
    cr.execute("""
        INSERT INTO leaders_tmpl_model_rel (template_id, model_id)
        SELECT id, leaders_model_id FROM product_template WHERE leaders_model_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)

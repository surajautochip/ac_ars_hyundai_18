def migrate(cr, version):
    cr.execute(
        """
        DELETE FROM ir_asset a
        USING ir_asset b
        WHERE a.directive = 'replace'
          AND a.path LIKE '/_custom/%'
          AND a.path = b.path
          AND a.target = b.target
          AND a.bundle = b.bundle
          AND a.id > b.id
        """
    )

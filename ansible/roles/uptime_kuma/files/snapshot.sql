-- One consistent read on the active SQLite database. Only the controller
-- consumes this result. Never redirect it to the terminal or to a log.
PRAGMA query_only = ON;
SELECT json_object(
  'otp_required', EXISTS (SELECT 1 FROM user WHERE twofa_status = 1),
  'unsupported',
    (SELECT count(*) FROM user) != 1
    OR EXISTS (SELECT 1 FROM monitor WHERE proxy_id IS NOT NULL OR subtype IS NOT NULL)
    OR EXISTS (SELECT 1 FROM monitor_tag)
    OR EXISTS (SELECT 1 FROM notification WHERE active != 1)
    OR EXISTS (SELECT 1 FROM status_page WHERE icon LIKE '/upload/%'
               OR coalesce(password, '') != '' OR published != 1 OR search_engine_index != 1)
    OR EXISTS (SELECT 1 FROM "group" WHERE public != 1 OR active != 1),
  'notifications', (SELECT json_group_array(json_object(
      'id', id, 'name', name, 'isDefault', is_default, 'config', json(config)
  )) FROM notification),
  'monitors', (SELECT json_group_array(json_object(
      'id', m.id, 'name', m.name, 'type', m.type, 'parent', p.name,
      'active', m.active, 'description', m.description, 'weight', m.weight,
      'interval', m.interval, 'retryInterval', m.retry_interval, 'maxretries', m.maxretries,
      'resendInterval', m.resend_interval, 'timeout', m.timeout, 'upsideDown', m.upside_down,
      'conditions', json(coalesce(m.conditions, '[]')),
      'notifications', (SELECT json_group_array(name) FROM (
          SELECT n.name FROM notification n JOIN monitor_notification mn ON n.id = mn.notification_id
          WHERE mn.monitor_id = m.id ORDER BY n.name
      )),
      'options', json(CASE m.type
        WHEN 'push' THEN json_object('pushToken', m.push_token)
        WHEN 'port' THEN json_object('hostname', m.hostname, 'port', m.port, 'ipFamily', m.ip_family)
        WHEN 'mysql' THEN json_object('databaseConnectionString', m.database_connection_string,
                                      'databaseQuery', m.database_query)
        WHEN 'http' THEN json_object(
          'url', m.url, 'method', m.method, 'body', m.body, 'headers', m.headers,
          'httpBodyEncoding', m.http_body_encoding, 'authMethod', m.auth_method,
          'basic_auth_user', m.basic_auth_user, 'basic_auth_pass', m.basic_auth_pass,
          'accepted_statuscodes', json(m.accepted_statuscodes_json), 'ipFamily', m.ip_family,
          'maxredirects', m.maxredirects, 'ignoreTls', m.ignore_tls, 'cacheBust', m.cache_bust,
          'expiryNotification', m.expiry_notification, 'domainExpiryNotification', m.domain_expiry_notification,
          'saveResponse', m.save_response, 'saveErrorResponse', m.save_error_response,
          'responseMaxLength', m.response_max_length, 'retryOnlyOnStatusCodeFailure', m.retry_only_on_status_code_failure
        )
        ELSE '{}' END)
  )) FROM monitor m LEFT JOIN monitor p ON p.id = m.parent),
  'pages', (SELECT json_group_array(json_object(
      'slug', s.slug, 'title', s.title, 'description', s.description, 'icon', s.icon, 'theme', s.theme,
      'autoRefreshInterval', s.auto_refresh_interval, 'showTags', s.show_tags, 'customCSS', s.custom_css,
      'footerText', s.footer_text, 'showPoweredBy', s.show_powered_by, 'rssTitle', s.rss_title,
      'analyticsId', s.analytics_id, 'analyticsScriptUrl', s.analytics_script_url, 'analyticsType', s.analytics_type,
      'showCertificateExpiry', s.show_certificate_expiry, 'showOnlyLastHeartbeat', s.show_only_last_heartbeat,
      'domainNameList', (SELECT json_group_array(domain) FROM status_page_cname WHERE status_page_id = s.id),
      'groups', (SELECT json_group_array(json_object(
          'id', g.id, 'name', g.name,
          'monitors', (SELECT json_group_array(json_object(
              'name', m.name, 'sendUrl', r.send_url, 'url', r.custom_url
          )) FROM (SELECT * FROM monitor_group WHERE group_id = g.id ORDER BY weight) r
              JOIN monitor m ON r.monitor_id = m.id)
      )) FROM (SELECT id, name FROM "group" WHERE status_page_id = s.id ORDER BY weight) g)
  )) FROM status_page s)
);

SET NAMES utf8mb4;      -- polskie znaki w danych startowych
SET time_zone = '+00:00'; -- daty w bazie zawsze w UTC (backend robi to samo przy połączeniu)

CREATE TABLE IF NOT EXISTS orders (
    id INT AUTO_INCREMENT PRIMARY KEY,
    status VARCHAR(32) NOT NULL DEFAULT 'nieprzypisane',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMP NULL DEFAULT NULL  -- miękkie usuwanie: NULL = aktywne, data = w archiwum
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS order_items (
    id INT AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    name VARCHAR(100) NOT NULL,
    qty INT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS menu (
    id INT AUTO_INCREMENT PRIMARY KEY,
    category VARCHAR(100) NOT NULL,
    name VARCHAR(100) NOT NULL,
    UNIQUE KEY menu_category_name (category, name)
) ENGINE=InnoDB;

-- historia zmian: kto i kiedy dodał, zmienił albo usunął zamówienie
CREATE TABLE IF NOT EXISTS order_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    action VARCHAR(16) NOT NULL,      -- dodano / zmieniono / usunięto
    field VARCHAR(32) NULL,           -- zmienione pole (np. status), NULL przy dodaniu i usunięciu
    old_value TEXT NULL,
    new_value TEXT NULL,              -- przy dodaniu: pozycje zamówienia
    changed_by VARCHAR(100) NOT NULL, -- kto (nagłówek X-User)
    changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY order_history_order (order_id, changed_at),
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
) ENGINE=InnoDB;

INSERT INTO orders (status) VALUES ('nieprzypisane');
SET @initial_order_id = LAST_INSERT_ID();

INSERT INTO order_items (order_id, name, qty) VALUES
    (@initial_order_id, 'Pizza', 2),
    (@initial_order_id, 'Cola', 1);

INSERT INTO order_history (order_id, action, new_value, changed_by) VALUES
    (@initial_order_id, 'dodano', '2× Pizza, 1× Cola', 'init.sql');

INSERT IGNORE INTO menu (category, name) VALUES
    ('Przystawki', 'Talerz wędlin'),
    ('Przystawki', 'Talerz serów'),
    ('Przystawki', 'Zupka'),
    ('Napoje', 'Cola'),
    ('Napoje', 'Woda'),
    ('Napoje', 'Sok pomarańczowy'),
    ('Napoje', 'Kawa'),
    ('Dania główne', 'Frytki'),
    ('Dania główne', 'Nuggetsy'),
    ('Dania główne', 'Pizza'),
    ('Dania główne', 'Burger'),
    ('Dania główne', 'Sushi'),
    ('Deser', 'Sernik'),
    ('Deser', 'Murzynek');
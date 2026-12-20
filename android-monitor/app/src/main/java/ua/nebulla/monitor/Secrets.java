package ua.nebulla.monitor;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class Secrets {
    private static final String ALIAS="nebulla.monitor.owner";
    static SharedPreferences prefs(Context c){ return c.getSharedPreferences("monitor",Context.MODE_PRIVATE); }
    static String url(Context c){ return prefs(c).getString("url",""); }
    static String validate(String raw) throws Exception {
        URI u=new URI(raw.trim());
        if (!"https".equalsIgnoreCase(u.getScheme()) || u.getHost()==null || u.getUserInfo()!=null
                || u.getQuery()!=null || u.getFragment()!=null) throw new Exception("Потрібна HTTPS-адреса без параметрів");
        String s=u.toASCIIString(); return s.endsWith("/")?s:s+"/";
    }
    private static SecretKey key() throws Exception {
        KeyStore ks=KeyStore.getInstance("AndroidKeyStore"); ks.load(null);
        if (!ks.containsAlias(ALIAS)){
            KeyGenerator gen=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            gen.generateKey();
        }
        return (SecretKey)ks.getKey(ALIAS,null);
    }
    static void save(Context c,String raw,String token) throws Exception {
        String url=validate(raw);
        if (!token.matches("[a-fA-F0-9]{64}")) throw new Exception("Введи 64-символьний ключ монітора з VPS");
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.ENCRYPT_MODE,key());
        byte[] encoded=cipher.doFinal(token.getBytes(StandardCharsets.UTF_8));
        prefs(c).edit().putString("url",url).putString("token",Base64.encodeToString(encoded,Base64.NO_WRAP))
            .putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP)).apply();
    }
    static String token(Context c) throws Exception {
        String token=prefs(c).getString("token",""), iv=prefs(c).getString("iv","");
        if(token.isEmpty()||iv.isEmpty()) throw new Exception("Ключ не налаштований");
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(iv,Base64.NO_WRAP)));
        return new String(cipher.doFinal(Base64.decode(token,Base64.NO_WRAP)),StandardCharsets.UTF_8);
    }
    static boolean configured(Context c){ return !url(c).isEmpty() && prefs(c).contains("token"); }
    static void clear(Context c) { prefs(c).edit().clear().apply(); try {KeyStore ks=KeyStore.getInstance("AndroidKeyStore");ks.load(null);ks.deleteEntry(ALIAS);}catch(Exception ignored){} }
}

#!/usr/bin/env python3
"""Build a signed APK with JDK 17 and Android SDK 35; no Gradle or Maven dependencies.
Set JAVA_HOME, ANDROID_HOME, REEL_SIGNING_DIR (private) and optionally REEL_APK_OUT.
Set REEL_INSTALL_ALONGSIDE_OLD=1 for a separately installable "Reel Media" app.
For a private build only, REEL_DEFAULT_SERVER can prefill the server URL on first launch.
The first build creates a private signing key; preserve it for future updates.
"""
import hashlib,json,os,pathlib,re,secrets,shutil,subprocess,tempfile,zipfile,xml.etree.ElementTree as ET
ROOT=pathlib.Path(__file__).resolve().parent
jdk=pathlib.Path(os.environ['JAVA_HOME']);sdk=pathlib.Path(os.environ['ANDROID_HOME'])
bt=sdk/'build-tools'/'35.0.0';jar=sdk/'platforms'/'android-35'/'android.jar'
private=pathlib.Path(os.environ['REEL_SIGNING_DIR']).resolve();private.mkdir(parents=True,exist_ok=True);private.chmod(0o700)
version=ET.parse(ROOT/'AndroidManifest.xml').getroot().get('{http://schemas.android.com/apk/res/android}versionName')
out=pathlib.Path(os.environ.get('REEL_APK_OUT',ROOT/('Reel-Android-'+version+'.apk'))).resolve();out.parent.mkdir(parents=True,exist_ok=True)
alongside=os.environ.get('REEL_INSTALL_ALONGSIDE_OLD')=='1'
default_server=os.environ.get('REEL_DEFAULT_SERVER','')
if default_server and not re.fullmatch(r'http://(?:(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])\.){3}(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]):[1-9][0-9]{0,4}',default_server):
 raise RuntimeError('REEL_DEFAULT_SERVER must be http://, an IPv4 address and a port')
exe='.exe' if os.name=='nt' else ''
def run(args,**kwargs):
 p=subprocess.run([str(x) for x in args],capture_output=True,text=True,**kwargs)
 if p.returncode:raise RuntimeError(p.stdout+'\n'+p.stderr)
 return p.stdout
java=jdk/'bin'/('java'+exe);javac=jdk/'bin'/('javac'+exe)
javac_command=[javac] if javac.exists() else [java,'-m','jdk.compiler/com.sun.tools.javac.Main']
secret=private/'signing.json';keystore=private/'reel-release.p12'
if not secret.exists():
 if keystore.exists():raise RuntimeError('Signing key exists but its password file is missing. Restore signing.json.')
 secret.write_text(json.dumps({'alias':'reel','password':secrets.token_urlsafe(36)},indent=2));secret.chmod(0o600)
keys=json.loads(secret.read_text());env=dict(os.environ,REEL_STORE_PASSWORD=keys['password'])
if not keystore.exists():
 run([jdk/'bin'/('keytool'+exe),'-genkeypair','-keystore',keystore,'-storetype','PKCS12','-alias',keys['alias'],'-keyalg','RSA','-keysize','3072','-validity','10000','-dname','CN=Reel','-storepass:env','REEL_STORE_PASSWORD','-keypass:env','REEL_STORE_PASSWORD'],env=env);keystore.chmod(0o600)
with tempfile.TemporaryDirectory(prefix='reel-apk-') as temp:
 build=pathlib.Path(temp);classes=build/'classes';classes.mkdir();dex=build/'dex';dex.mkdir()
 manifest_path=ROOT/'AndroidManifest.xml'
 if alongside:
  android_name='{http://schemas.android.com/apk/res/android}name'
  android_label='{http://schemas.android.com/apk/res/android}label'
  ET.register_namespace('android','http://schemas.android.com/apk/res/android')
  manifest=ET.parse(manifest_path);root=manifest.getroot()
  root.set('package','com.reelmedia.reel.media')
  application=root.find('application');application.set(android_label,'Reel Media')
  application.find('activity').set(android_name,'com.reelmedia.reel.MainActivity')
  manifest_path=build/'AndroidManifest.xml';manifest.write(manifest_path,encoding='utf-8',xml_declaration=True)
 run([bt/('aapt2'+exe),'compile','--dir',ROOT/'res','-o',build/'resources.zip'])
 run([bt/('aapt2'+exe),'link','-o',build/'unsigned.apk','-I',jar,'--manifest',manifest_path,'--min-sdk-version','26','--target-sdk-version','35',build/'resources.zip'])
 sources=sorted(p for p in (ROOT/'src').rglob('*.java') if p.name!='BuildInfo.java')
 generated=build/'generated'/'com'/'reelmedia'/'reel'/'BuildInfo.java';generated.parent.mkdir(parents=True)
 info=(ROOT/'src'/'com'/'reelmedia'/'reel'/'BuildInfo.java').read_text(encoding='utf-8')
 if default_server:
  info,n=re.subn(r'DEFAULT_SERVER = "[^"]*";','DEFAULT_SERVER = '+json.dumps(default_server)+';',info)
  if n!=1:raise RuntimeError('BuildInfo.java does not declare DEFAULT_SERVER once.')
 generated.write_text(info,encoding='utf-8')
 run([*javac_command,'--release','8','-encoding','UTF-8','-classpath',jar,'-d',classes,*sources,generated])
 run([*javac_command,'--release','8','-classpath',classes,'-d',classes,ROOT/'tests'/'AddressTest.java',ROOT/'tests'/'RemoteTest.java'])
 tests=run([java,'-cp',classes,'AddressTest']);print(tests.strip())
 # The TV remote's protocol core (offline checks; tests/phone-remote.py runs it against stand-in TVs).
 remote_tests=run([java,'-cp',classes,'com.reelmedia.reel.remote.RemoteTest']);print(remote_tests.strip().splitlines()[-1]);tests+=chr(10)+remote_tests
 (classes/'AddressTest.class').unlink()
 for p in (classes/'com'/'reelmedia'/'reel'/'remote').glob('RemoteTest*.class'):p.unlink()
 with zipfile.ZipFile(build/'classes.jar','w',zipfile.ZIP_DEFLATED) as z:
  for p in sorted(classes.rglob('*.class')):z.write(p,p.relative_to(classes))
 run([java,'-cp',bt/'lib'/'d8.jar','com.android.tools.r8.D8','--release','--min-api','26','--lib',jar,'--output',dex,build/'classes.jar'])
 with zipfile.ZipFile(build/'unsigned.apk','a',zipfile.ZIP_DEFLATED) as z:
  for p in sorted(dex.glob('*.dex')):z.write(p,p.name)
  z.write(ROOT.parent/'LICENSE','assets/LICENSE')
  for name in ('player-fullscreen.css','player-fullscreen.js'):z.write(ROOT.parent/'web'/name,'assets/'+name)
 run([bt/('zipalign'+exe),'-f','-p','4',build/'unsigned.apk',build/'aligned.apk'])
 signer=[java,'-jar',bt/'lib'/'apksigner.jar']
 run([*signer,'sign','--ks',keystore,'--ks-key-alias',keys['alias'],'--ks-pass','env:REEL_STORE_PASSWORD','--key-pass','env:REEL_STORE_PASSWORD','--v4-signing-enabled','false','--out',out,build/'aligned.apk'],env=env)
 verify=run([*signer,'verify','--verbose','--print-certs',out]);run([bt/('zipalign'+exe),'-c','-p','4',out])
 manifest=run([bt/('aapt2'+exe),'dump','badging',out])
 verification=out.with_suffix('.verification.txt') if alongside else out.parent/'Android-build-verification.txt'
 verification.write_text(tests+'\n'+verify+'\n'+manifest+'\nSHA256 '+hashlib.sha256(out.read_bytes()).hexdigest()+'\n')
 print(verify);print('APK:',out.name,'bytes:',out.stat().st_size)
